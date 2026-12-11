"""Technical indicators as full series (one value per bar, None while warming up), for any timeframe.

The industry-standard set: moving averages (SMA, EMA, WMA), MACD, RSI, Stochastic, StochRSI,
Williams %R, CCI, MFI, ROC, ADX/+DI/-DI, Aroon, Parabolic SAR, Bollinger Bands (%B, bandwidth),
Keltner Channels, Donchian Channels, Ichimoku, OBV, Chaikin Money Flow, ATR, Supertrend, VWAP, volume,
pivot points (classic / Fibonacci / Camarilla; daily, weekly, monthly) and Fibonacci retracement levels.
Formulas follow the usual definitions (Wilder smoothing for RSI/ATR/ADX).

Every indicator is in IND: name -> (params {name: (min, max, default, type)}, kind, fn(S, **params)).
kind: "price" (same scale as price), "osc" (oscillator with a numeric range), "volume", "dir" (+1/-1).
S is a recipes.Series (o, h, l, c, v lists and a date list).
"""
import math


def sma(x, n):
    out, s, q = [], 0.0, []
    for v in x:
        if v is None:
            out.append(None)
            continue
        q.append(v)
        s += v
        if len(q) > n:
            s -= q.pop(0)
        out.append(s / n if len(q) == n else None)
    return out


def ema(x, n):
    k, e, out = 2 / (n + 1), None, []
    for v in x:
        if v is None:
            out.append(e)
            continue
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def wma(x, n):
    w = list(range(1, n + 1))
    tot = sum(w)
    return [None if i < n - 1 or any(v is None for v in x[i - n + 1:i + 1])
            else sum(a * b for a, b in zip(x[i - n + 1:i + 1], w)) / tot for i in range(len(x))]


def rma(x, n):
    """Wilder's smoothing."""
    out, s, seen = [], None, []
    for v in x:
        if v is None:
            out.append(None)
            continue
        if s is None:
            seen.append(v)
            if len(seen) < n:
                out.append(None)
                continue
            s = sum(seen) / n
        else:
            s = (s * (n - 1) + v) / n
        out.append(s)
    return out


def rolling(x, n, fn):
    return [fn(x[i - n + 1:i + 1]) if i >= n - 1 else None for i in range(len(x))]


def stdev(x, n):
    def f(w):
        m = sum(w) / n
        return math.sqrt(sum((v - m) ** 2 for v in w) / n)
    return rolling(x, n, f)


def tr(S):
    out = [S.h[0] - S.l[0]]
    for i in range(1, len(S.c)):
        out.append(max(S.h[i] - S.l[i], abs(S.h[i] - S.c[i - 1]), abs(S.l[i] - S.c[i - 1])))
    return out


def _div(a, b):
    return None if a is None or b in (None, 0) else a / b


# ---------------- indicators ----------------

def i_rsi(S, period):
    g = [0.0] + [max(0.0, b - a) for a, b in zip(S.c, S.c[1:])]
    lo = [0.0] + [max(0.0, a - b) for a, b in zip(S.c, S.c[1:])]
    ag, al = rma(g[1:], period), rma(lo[1:], period)
    return [None] + [None if a is None else (100.0 if b == 0 else 100 - 100 / (1 + a / b)) for a, b in zip(ag, al)]


def _stoch_raw(S, period):
    hh, ll = rolling(S.h, period, max), rolling(S.l, period, min)
    return [None if h is None else (50.0 if h == l else 100 * (c - l) / (h - l)) for h, l, c in zip(hh, ll, S.c)]


def i_stoch_k(S, period, smooth):
    return sma(_stoch_raw(S, period), smooth)


def i_stoch_d(S, period, smooth, d_smooth=3):
    return sma(sma(_stoch_raw(S, period), smooth), d_smooth)


def i_stochrsi(S, period):
    r = i_rsi(S, period)
    out = []
    for i in range(len(r)):
        w = [v for v in r[max(0, i - period + 1):i + 1] if v is not None]
        out.append(None if len(w) < period else (50.0 if max(w) == min(w) else 100 * (r[i] - min(w)) / (max(w) - min(w))))
    return out


def i_williams_r(S, period):
    hh, ll = rolling(S.h, period, max), rolling(S.l, period, min)
    return [None if h is None else (-50.0 if h == l else -100 * (h - c) / (h - l)) for h, l, c in zip(hh, ll, S.c)]


def i_cci(S, period):
    tp = [(h + l + c) / 3 for h, l, c in zip(S.h, S.l, S.c)]
    m = sma(tp, period)
    out = []
    for i in range(len(tp)):
        if m[i] is None:
            out.append(None)
            continue
        md = sum(abs(v - m[i]) for v in tp[i - period + 1:i + 1]) / period
        out.append(0.0 if md == 0 else (tp[i] - m[i]) / (0.015 * md))
    return out


def i_mfi(S, period):
    tp = [(h + l + c) / 3 for h, l, c in zip(S.h, S.l, S.c)]
    pos, neg = [0.0], [0.0]
    for i in range(1, len(tp)):
        f = tp[i] * S.v[i]
        pos.append(f if tp[i] > tp[i - 1] else 0.0)
        neg.append(f if tp[i] < tp[i - 1] else 0.0)
    out = []
    for i in range(len(tp)):
        if i < period:
            out.append(None)
            continue
        p, n = sum(pos[i - period + 1:i + 1]), sum(neg[i - period + 1:i + 1])
        out.append(100.0 if n == 0 else 100 - 100 / (1 + p / n))
    return out


def i_roc(S, period):
    return [None if i < period or S.c[i - period] == 0 else (S.c[i] / S.c[i - period] - 1) * 100 for i in range(len(S.c))]


def _dmi(S, period):
    pdm, ndm = [0.0], [0.0]
    for i in range(1, len(S.c)):
        up, dn = S.h[i] - S.h[i - 1], S.l[i - 1] - S.l[i]
        pdm.append(up if up > dn and up > 0 else 0.0)
        ndm.append(dn if dn > up and dn > 0 else 0.0)
    t, sp, sn = rma(tr(S), period), rma(pdm, period), rma(ndm, period)
    pdi = [None if a is None or not b else 100 * a / b for a, b in zip(sp, t)]
    ndi = [None if a is None or not b else 100 * a / b for a, b in zip(sn, t)]
    dx = [None if p is None or n is None else (0.0 if p + n == 0 else 100 * abs(p - n) / (p + n)) for p, n in zip(pdi, ndi)]
    return pdi, ndi, rma(dx, period)


def i_adx(S, period):
    return _dmi(S, period)[2]


def i_plus_di(S, period):
    return _dmi(S, period)[0]


def i_minus_di(S, period):
    return _dmi(S, period)[1]


def _aroon(S, period):
    up, dn = [], []
    for i in range(len(S.c)):
        if i < period:
            up.append(None)
            dn.append(None)
            continue
        wh, wl = S.h[i - period:i + 1], S.l[i - period:i + 1]
        since_h = period - max(range(period + 1), key=lambda k: (wh[k], k))
        since_l = period - max(range(period + 1), key=lambda k: (-wl[k], k))
        up.append(100 * (period - since_h) / period)
        dn.append(100 * (period - since_l) / period)
    return up, dn


def i_aroon_up(S, period):
    return _aroon(S, period)[0]


def i_aroon_down(S, period):
    return _aroon(S, period)[1]


def i_aroon_osc(S, period):
    u, d = _aroon(S, period)
    return [None if a is None else a - b for a, b in zip(u, d)]


def i_psar(S, step, max_step):
    n = len(S.c)
    if n < 3:
        return [None] * n
    up, af, ep, sar = S.c[1] >= S.c[0], step, (S.h[0] if S.c[1] >= S.c[0] else S.l[0]), (S.l[0] if S.c[1] >= S.c[0] else S.h[0])
    out = [None]
    for i in range(1, n):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, S.l[i - 1], S.l[i - 2] if i > 1 else S.l[i - 1])
            if S.l[i] < sar:
                up, sar, ep, af = False, ep, S.l[i], step
            elif S.h[i] > ep:
                ep, af = S.h[i], min(max_step, af + step)
        else:
            sar = max(sar, S.h[i - 1], S.h[i - 2] if i > 1 else S.h[i - 1])
            if S.h[i] > sar:
                up, sar, ep, af = True, ep, S.h[i], step
            elif S.l[i] < ep:
                ep, af = S.l[i], min(max_step, af + step)
        out.append(sar)
    return out


def _bb(S, period, mult):
    m, sd = sma(S.c, period), stdev(S.c, period)
    u = [None if a is None else a + mult * b for a, b in zip(m, sd)]
    lo = [None if a is None else a - mult * b for a, b in zip(m, sd)]
    return u, m, lo


def i_bb_upper(S, period, mult):
    return _bb(S, period, mult)[0]


def i_bb_middle(S, period, mult):
    return _bb(S, period, mult)[1]


def i_bb_lower(S, period, mult):
    return _bb(S, period, mult)[2]


def i_bb_pctb(S, period, mult):
    u, _, lo = _bb(S, period, mult)
    return [None if a is None or a == b else (c - b) / (a - b) for a, b, c in zip(u, lo, S.c)]


def i_bb_width(S, period, mult):
    u, m, lo = _bb(S, period, mult)
    return [None if a is None or not mm else (a - b) / mm for a, mm, b in zip(u, m, lo)]


def _kc(S, period, mult):
    m, a = ema(S.c, period), rma(tr(S), period)
    return ([None if x is None or y is None else x + mult * y for x, y in zip(m, a)],
            [None if x is None or y is None else x - mult * y for x, y in zip(m, a)])


def i_kc_upper(S, period, mult):
    return _kc(S, period, mult)[0]


def i_kc_lower(S, period, mult):
    return _kc(S, period, mult)[1]


def i_donchian_high(S, period):
    """Highest high of the previous `period` bars (today excluded, so a close above it is a breakout)."""
    return [None if i < period else max(S.h[i - period:i]) for i in range(len(S.c))]


def i_donchian_low(S, period):
    return [None if i < period else min(S.l[i - period:i]) for i in range(len(S.c))]


def _mid(S, n):
    hh, ll = rolling(S.h, n, max), rolling(S.l, n, min)
    return [None if a is None else (a + b) / 2 for a, b in zip(hh, ll)]


# Ichimoku: tenkan / kijun / senkou lengths (classic 9 / 26 / 52); the cloud is shifted forward by the kijun length
def i_ichimoku_tenkan(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    return _mid(S, tenkan)


def i_ichimoku_kijun(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    return _mid(S, kijun)


def i_ichimoku_span_a(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    return _shift(_spans(S, tenkan, kijun, senkou)[0], displacement)


def i_ichimoku_span_b(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    return _shift(_spans(S, tenkan, kijun, senkou)[1], displacement)


def _spans(S, tenkan, kijun, senkou):
    """(span A, span B) unshifted: the cloud as computed at each bar (it is drawn `kijun` bars ahead)."""
    t, k, b = _mid(S, tenkan), _mid(S, kijun), _mid(S, senkou)
    return [None if x is None or y is None else (x + y) / 2 for x, y in zip(t, k)], b


def _shift(xs, n):
    return [None] * n + xs[:-n] if len(xs) > n else [None] * len(xs)


def i_ichimoku_cloud_top(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    a, b = (_shift(x, displacement) for x in _spans(S, tenkan, kijun, senkou))
    return [None if x is None or y is None else max(x, y) for x, y in zip(a, b)]


def i_ichimoku_cloud_bottom(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    a, b = (_shift(x, displacement) for x in _spans(S, tenkan, kijun, senkou))
    return [None if x is None or y is None else min(x, y) for x, y in zip(a, b)]


def i_ichimoku_future_span_a(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    """The cloud's span A that will be drawn `displacement` bars ahead (known now: no look-ahead)."""
    return _spans(S, tenkan, kijun, senkou)[0]


def i_ichimoku_future_span_b(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    return _spans(S, tenkan, kijun, senkou)[1]


def i_ichimoku_cloud_thickness(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    """The cloud under the current bar, thickness in % of price."""
    top, bot = (i_ichimoku_cloud_top(S, tenkan, kijun, senkou, displacement),
                i_ichimoku_cloud_bottom(S, tenkan, kijun, senkou, displacement))
    return [None if a is None or b is None or not c else (a - b) / c * 100 for a, b, c in zip(top, bot, S.c)]


def i_ichimoku_chikou_gap(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    """The lagging span against the price it is drawn beside: close vs the close `displacement` bars ago, in %."""
    c, d = S.c, displacement
    return [None if i < d or not c[i - d] else (c[i] / c[i - d] - 1) * 100 for i in range(len(c))]


def i_ichimoku_kijun_dist(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    """How far price is stretched from the kijun (base line), in %."""
    return [None if k is None or not k else (c / k - 1) * 100 for c, k in zip(S.c, _mid(S, kijun))]


def i_ichimoku_cloud_dist(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    """How far price is outside the cloud, in %: above its top (> 0), below its bottom (< 0), inside = 0."""
    top = i_ichimoku_cloud_top(S, tenkan, kijun, senkou, displacement)
    bot = i_ichimoku_cloud_bottom(S, tenkan, kijun, senkou, displacement)
    return [None if a is None or b is None or not c else ((c / a - 1) * 100 if c > a else (c / b - 1) * 100 if c < b
                                                         else 0.0) for a, b, c in zip(top, bot, S.c)]


def i_ichimoku_cloud_pos(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    """Where price sits in the cloud: 0 = its bottom, 1 = its top, 0.5 = the middle; below 0 / above 1 = outside
    (clamped to -2 .. 3: a hair-thin cloud would otherwise give huge numbers)."""
    top = i_ichimoku_cloud_top(S, tenkan, kijun, senkou, displacement)
    bot = i_ichimoku_cloud_bottom(S, tenkan, kijun, senkou, displacement)
    return [None if a is None or b is None else (0.5 if a == b else max(-2.0, min(3.0, (c - b) / (a - b))))
            for a, b, c in zip(top, bot, S.c)]


def i_ichimoku_future_gap(S, tenkan=9, kijun=26, senkou=52, displacement=26):
    """The cloud ahead: span A minus span B in % of price (> 0 bullish; near 0 = a twist is coming)."""
    a, b = _spans(S, tenkan, kijun, senkou)
    return [None if x is None or y is None or not c else (x - y) / c * 100 for x, y, c in zip(a, b, S.c)]


# ---------------- from the old Indicator Forge (DreadFoxTrader 1.0) ----------------

def _linreg_end(x, n):
    """The least-squares line through the last n values, evaluated at the newest one."""
    out = [None] * len(x)
    xs = list(range(n))
    mx = (n - 1) / 2
    den = sum((k - mx) ** 2 for k in xs)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        if any(v is None for v in w):
            continue
        my = sum(w) / n
        slope = sum((k - mx) * (v - my) for k, v in zip(xs, w)) / den
        out[i] = my + slope * (n - 1 - mx)
    return out


def i_ttm_momentum(S, length):
    """TTM Squeeze momentum, in % of price: the linear-regression value of close minus the midpoint of (Donchian
    middle, SMA)."""
    hh, ll, m = rolling(S.h, length, max), rolling(S.l, length, min), sma(S.c, length)
    src = [None if a is None or b is None or mm is None else c - ((a + b) / 2 + mm) / 2
           for a, b, mm, c in zip(hh, ll, m, S.c)]
    return [None if x is None or not c else x / c * 100 for x, c in zip(_linreg_end(src, length), S.c)]


def i_ttm_squeeze(S, bb_length, bb_mult, kc_length, kc_mult):
    """TTM Squeeze state: 1 = on (Bollinger Bands inside the Keltner Channel: volatility coiled), 0 = off."""
    bu, _, bl = _bb(S, bb_length, bb_mult)
    m, rng = sma(S.c, kc_length), sma(tr(S), kc_length)
    return [None if None in (a, b, mm, r) else (1.0 if a < mm + kc_mult * r and b > mm - kc_mult * r else 0.0)
            for a, b, mm, r in zip(bu, bl, m, rng)]


def _ha(S):
    o, c = [], []
    for i in range(len(S.c)):
        hc = (S.o[i] + S.h[i] + S.l[i] + S.c[i]) / 4
        ho = (S.o[i] + S.c[i]) / 2 if i == 0 else (o[-1] + c[-1]) / 2
        o.append(ho)
        c.append(hc)
    return o, c


def i_ha_open(S):
    return _ha(S)[0]


def i_ha_close(S):
    return _ha(S)[1]


def i_ha_trend(S, doji_pct):
    """Heikin-Ashi candle: +1 bullish, -1 bearish, 0 doji (body within doji_pct % of price)."""
    o, c = _ha(S)
    return [0.0 if abs(b - a) <= max(abs(a), 1e-9) * doji_pct / 100 else (1.0 if b > a else -1.0) for a, b in zip(o, c)]


def i_rel_volume(S, period):
    """Relative volume: this bar's volume / the average of the previous `period` bars."""
    v = S.v
    out = [None] * len(v)
    s = 0.0
    for i in range(len(v)):
        if i >= period:
            out[i] = v[i] / (s / period) if s else None
            s -= v[i - period]
        s += v[i]
    return out


_MA = {0: sma, 1: ema, 2: wma}


def i_ma_slope(S, ma_type, period, lag):
    """A moving average's derivative: its % change over `lag` bars (ma_type 0 = SMA, 1 = EMA, 2 = WMA)."""
    m = _MA[int(ma_type)](S.c, period)
    return [None if i < lag or m[i] is None or not m[i - lag] else (m[i] / m[i - lag] - 1) * 100 for i in range(len(m))]


def i_macd_slope(S, fast, slow, signal, lag):
    """The MACD line's derivative: its change over `lag` bars, in % of price."""
    m = i_macd(S, fast, slow, signal)
    return [None if i < lag or m[i] is None or m[i - lag] is None or not S.c[i] else (m[i] - m[i - lag]) / S.c[i] * 100
            for i in range(len(m))]


def i_vwap_dist(S):
    """How far price is from VWAP, in % (intraday; on daily bars, from the typical price)."""
    return [None if not w else (c / w - 1) * 100 for c, w in zip(S.c, i_vwap(S))]


def i_donchian_mid(S, period):
    return [None if a is None else (a + b) / 2 for a, b in zip(i_donchian_high(S, period), i_donchian_low(S, period))]


def i_donchian_pos(S, period):
    """Where close sits in the prior `period`-bar channel: 0 = its low, 1 = its high (outside: < 0 or > 1)."""
    return [None if a is None or a == b else (c - b) / (a - b)
            for a, b, c in zip(i_donchian_high(S, period), i_donchian_low(S, period), S.c)]


def i_rsi_slope(S, period, lag):
    """The RSI's derivative: how many points RSI(period) moved over the last `lag` bars."""
    r = i_rsi(S, period)
    return [None if i < lag or r[i] is None or r[i - lag] is None else r[i] - r[i - lag] for i in range(len(r))]


def i_rsi_accel(S, period, lag):
    """The RSI's second derivative: is its slope speeding up (> 0) or slowing (< 0)."""
    s = i_rsi_slope(S, period, lag)
    return [None if i < lag or s[i] is None or s[i - lag] is None else s[i] - s[i - lag] for i in range(len(s))]


def i_obv(S):
    out, v = [0.0], 0.0
    for i in range(1, len(S.c)):
        v += S.v[i] if S.c[i] > S.c[i - 1] else -S.v[i] if S.c[i] < S.c[i - 1] else 0
        out.append(v)
    return out


def i_obv_ema(S, period):
    return ema(i_obv(S), period)


def i_cmf(S, period):
    mfv = [0.0 if h == l else ((c - l) - (h - c)) / (h - l) * v for h, l, c, v in zip(S.h, S.l, S.c, S.v)]
    out = []
    for i in range(len(S.c)):
        if i < period - 1:
            out.append(None)
            continue
        vol = sum(S.v[i - period + 1:i + 1])
        out.append(0.0 if vol == 0 else sum(mfv[i - period + 1:i + 1]) / vol)
    return out


def i_atr(S, period):
    return rma(tr(S), period)


def i_atr_pct(S, period):
    return [None if a is None or not c else a / c * 100 for a, c in zip(rma(tr(S), period), S.c)]


def i_supertrend(S, period, mult):
    a = rma(tr(S), period)
    fu = fl = None
    d, started, out = 1, False, []
    for i in range(len(S.c)):
        if a[i] is None:
            out.append(None)
            continue
        mid = (S.h[i] + S.l[i]) / 2
        bu, bl = mid + mult * a[i], mid - mult * a[i]
        pc = S.c[i - 1] if i else S.c[i]
        fu = bu if fu is None or bu < fu or pc > fu else fu
        fl = bl if fl is None or bl > fl or pc < fl else fl
        if not started:
            d, started = (1 if S.c[i] >= fl else -1), True
        elif d == 1 and S.c[i] < fl:
            d = -1
        elif d == -1 and S.c[i] > fu:
            d = 1
        out.append(float(d))
    return out


def _macd(S, fast, slow, signal):
    line = [a - b for a, b in zip(ema(S.c, fast), ema(S.c, slow))]
    sig = ema(line, signal)
    warm = slow + signal
    line = [None if i < slow else x for i, x in enumerate(line)]
    sig = [None if i < warm else x for i, x in enumerate(sig)]
    return line, sig, [None if a is None or b is None else a - b for a, b in zip(line, sig)]


def i_macd(S, fast, slow, signal):
    return _macd(S, fast, slow, signal)[0]


def i_macd_signal(S, fast, slow, signal):
    return _macd(S, fast, slow, signal)[1]


def i_macd_hist(S, fast, slow, signal):
    return _macd(S, fast, slow, signal)[2]


def _vwap_day(d: str) -> str:
    """The trading day a bar belongs to: from 4:00 ET (pre-market) to 4:00 ET the next day, so the evening and
    overnight bars belong to the day they follow (for regular-session bars this is just their date)."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    t = datetime.fromisoformat(d.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    return (t - timedelta(hours=4)).date().isoformat()


def i_vwap(S):
    """Session VWAP for intraday bars (resets each trading day at 4:00 ET); typical price on daily bars."""
    out, pv, vv, day = [], 0.0, 0.0, None
    for d, h, l, c, v in zip(S.d, S.h, S.l, S.c, S.v):
        tp = (h + l + c) / 3
        if len(d) <= 10:
            out.append(tp)
            continue
        k = _vwap_day(d)
        if k != day:
            day, pv, vv = k, 0.0, 0.0
        pv += tp * v
        vv += v
        out.append(pv / vv if vv else tp)
    return out


# ---- pivot points: support / resistance from the previous finished day, week or month ----
# period 0 = day, 1 = week, 2 = month; style 0 = classic, 1 = Fibonacci, 2 = Camarilla; session 0 = regular-hours bars
# only, 1 = every bar the strategy reads (pre-market / after-hours / overnight too on around-the-clock strategies; on
# regular-hours strategies both are the same). Webull's pivot lines are classic, weekly, session 1.
PIVOT_LEVELS = ("p", "r1", "r2", "r3", "s1", "s2", "s3")


def _period_key(d: str, period: int) -> str:
    """The day / week / month a bar trades in. Intraday bars belong to their trading day (4:00 ET to 4:00 ET, as
    VWAP), and Sunday-night overnight bars to the Monday they lead into."""
    from datetime import date, timedelta
    day = date.fromisoformat(d[:10] if len(d) <= 10 else _vwap_day(d))
    if day.weekday() >= 5:
        day += timedelta(days=7 - day.weekday())
    if period == 0:
        return day.isoformat()
    if period == 1:
        y, w, _ = day.isocalendar()
        return f"{y}-W{w:02d}"
    return day.isoformat()[:7]


def _memo(S, key, fn):
    m = getattr(S, "_memo", None)
    return m(key, fn) if m else fn()


def _pivot_hlc(S, period, session):
    """Per bar, (high, low, close) of the previous FINISHED period (None until one is complete: the first period in
    the data is usually partial, so it never counts). A period with no counted bars keeps the one before it."""
    def f():
        keys = [_period_key(d, period) for d in S.d]
        out, prev, cur, key, started = [], None, None, keys[0] if keys else None, False
        for i, k in enumerate(keys):
            if k != key:
                if started and cur:
                    prev = cur
                started, key, cur = True, k, None
            out.append(prev)
            if session == 0 and not S.rth[i]:
                continue
            h, l, c = S.h[i], S.l[i], S.c[i]
            cur = (h, l, c) if cur is None else (max(cur[0], h), min(cur[1], l), c)
        return out
    return _memo(S, ("pivot_hlc", period, session), f)


def _pivot_set(hlc, style):
    h, l, c = hlc
    p, r = (h + l + c) / 3, h - l
    if style == 1:                                   # Fibonacci pivots
        return {"p": p, "r1": p + 0.382 * r, "r2": p + 0.618 * r, "r3": p + r,
                "s1": p - 0.382 * r, "s2": p - 0.618 * r, "s3": p - r}
    if style == 2:                                   # Camarilla
        return {"p": p, "r1": c + r * 1.1 / 12, "r2": c + r * 1.1 / 6, "r3": c + r * 1.1 / 4,
                "s1": c - r * 1.1 / 12, "s2": c - r * 1.1 / 6, "s3": c - r * 1.1 / 4}
    return {"p": p, "r1": 2 * p - l, "r2": p + r, "r3": h + 2 * (p - l),     # classic (floor) pivots
            "s1": 2 * p - h, "s2": p - r, "s3": l - 2 * (h - p)}


def _pivots(S, period, session, style):
    return _memo(S, ("pivots", period, session, style),
                 lambda: [None if x is None else _pivot_set(x, style) for x in _pivot_hlc(S, period, session)])


def _pivot_fn(level):
    def f(S, period=1, style=0, session=1):
        return [None if x is None else x[level] for x in _pivots(S, period, session, style)]
    f.__name__ = f"i_pivot_{level}"
    return f


def i_pivot_pos(S, period=1, style=0, session=1):
    """Where close sits among the pivot lines: 0 = the pivot, +1 = R1, -1 = S1 (beyond: above 1 / below -1)."""
    out = []
    for x, c in zip(_pivots(S, period, session, style), S.c):
        if x is None:
            out.append(None)
            continue
        p = x["p"]
        span = (x["r1"] - p) if c >= p else (p - x["s1"])
        out.append((c - p) / span if span > 0 else 0.0)
    return out


# ---- Fibonacci retracement over the swing of the previous `lookback` bars ----
# level 0..6 = 0%, 23.6%, 38.2%, 50%, 61.8%, 78.6%, 100% (fixed ratios, so breeding can't tune them to noise);
# direction 0 = measured up from the swing low (0% = low, 100% = high: how Webull labels a drawn retracement);
# direction 1 = a true retracement of the latest move: after a rise (the high came last) measured DOWN from the high,
# after a fall measured UP from the low; session 0 = the swing's high / low from regular-hours bars only (a bad
# after-hours print can't move the anchors), 1 = from every bar the strategy reads.
FIB = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)


def _fib_swing(S, lookback, session):
    """Per bar: (high, its index, low, its index) over the previous `lookback` bars (this bar excluded, like the
    Donchian channel, so a decision never sees its own bar's extremes), or None. Monotonic queues: O(n)."""
    def f():
        from collections import deque
        n, out, qh, ql = len(S.c), [], deque(), deque()
        for i in range(n):
            j = i - 1
            if j >= 0 and (session == 1 or S.rth[j]):
                while qh and S.h[qh[-1]] <= S.h[j]:
                    qh.pop()
                qh.append(j)
                while ql and S.l[ql[-1]] >= S.l[j]:
                    ql.pop()
                ql.append(j)
            while qh and qh[0] < i - lookback:
                qh.popleft()
            while ql and ql[0] < i - lookback:
                ql.popleft()
            out.append((S.h[qh[0]], qh[0], S.l[ql[0]], ql[0]) if i >= lookback and qh and ql else None)
        return out
    return _memo(S, ("fib_swing", lookback, session), f)


def _fib_from_high(sw, direction):
    """True when levels are measured down from the high (direction 1 after a rise)."""
    return direction == 1 and sw[1] > sw[3]


def i_fib_level(S, lookback=100, level=4, direction=0, session=0):
    f = FIB[max(0, min(6, int(level)))]
    out = []
    for sw in _fib_swing(S, lookback, session):
        if sw is None:
            out.append(None)
            continue
        hi, lo = sw[0], sw[2]
        out.append(hi - f * (hi - lo) if _fib_from_high(sw, direction) else lo + f * (hi - lo))
    return out


def i_fib_pos(S, lookback=100, direction=0, session=0):
    """Where close sits on the Fibonacci scale, as a fraction on the same scale as fib_level (0.618 = at the 61.8%
    line; below 0 or above 1 = outside the swing)."""
    out = []
    for sw, c in zip(_fib_swing(S, lookback, session), S.c):
        if sw is None or sw[0] == sw[2]:
            out.append(None)
            continue
        hi, lo = sw[0], sw[2]
        out.append((hi - c) / (hi - lo) if _fib_from_high(sw, direction) else (c - lo) / (hi - lo))
    return out


def i_fib_move(S, lookback=100, session=0):
    """The swing's direction: +1 when its high came after its low (a rise), -1 after a fall."""
    return [None if sw is None else (1 if sw[1] > sw[3] else -1) for sw in _fib_swing(S, lookback, session)]


P, LEN = "price", (2, 250, 20, int)
PIV = {"period": (0, 2, 1, int), "style": (0, 2, 0, int), "session": (0, 1, 1, int)}
FIBP = {"lookback": (5, 500, 100, int), "direction": (0, 1, 0, int), "session": (0, 1, 0, int)}
ICHI = {"tenkan": (5, 30, 9, int), "kijun": (10, 60, 26, int), "senkou": (20, 120, 52, int),
        "displacement": (10, 60, 26, int)}
OSC = (3, 50, 14, int)                   # oscillator lengths
MACD = {"fast": (2, 50, 12, int), "slow": (5, 150, 26, int), "signal": (2, 50, 9, int)}
IND = {
    "close": ({}, P, lambda S: S.c), "open": ({}, P, lambda S: S.o), "high": ({}, P, lambda S: S.h),
    "low": ({}, P, lambda S: S.l), "volume": ({}, "volume", lambda S: S.v),
    "volume_sma": ({"period": LEN}, "volume", lambda S, period: sma(S.v, period)),
    "sma": ({"period": (2, 250, 50, int)}, P, lambda S, period: sma(S.c, period)),
    "ema": ({"period": (2, 250, 20, int)}, P, lambda S, period: ema(S.c, period)),
    "wma": ({"period": (2, 100, 20, int)}, P, lambda S, period: wma(S.c, period)),
    "vwap": ({}, P, i_vwap),
    "bb_upper": ({"period": LEN, "mult": (0.5, 4, 2, float)}, P, i_bb_upper),
    "bb_middle": ({"period": LEN, "mult": (0.5, 4, 2, float)}, P, i_bb_middle),
    "bb_lower": ({"period": LEN, "mult": (0.5, 4, 2, float)}, P, i_bb_lower),
    "kc_upper": ({"period": LEN, "mult": (0.5, 4, 2, float)}, P, i_kc_upper),
    "kc_lower": ({"period": LEN, "mult": (0.5, 4, 2, float)}, P, i_kc_lower),
    "donchian_high": ({"period": LEN}, P, i_donchian_high),
    "donchian_low": ({"period": LEN}, P, i_donchian_low),
    "psar": ({"step": (0.01, 0.05, 0.02, float), "max_step": (0.1, 0.4, 0.2, float)}, P, i_psar),
    "ichimoku_tenkan": (ICHI, P, i_ichimoku_tenkan), "ichimoku_kijun": (ICHI, P, i_ichimoku_kijun),
    "ichimoku_span_a": (ICHI, P, i_ichimoku_span_a), "ichimoku_span_b": (ICHI, P, i_ichimoku_span_b),
    "ichimoku_cloud_top": (ICHI, P, i_ichimoku_cloud_top), "ichimoku_cloud_bottom": (ICHI, P, i_ichimoku_cloud_bottom),
    "ichimoku_future_span_a": (ICHI, P, i_ichimoku_future_span_a),
    "ichimoku_future_span_b": (ICHI, P, i_ichimoku_future_span_b),
    "ichimoku_cloud_thickness": (ICHI, "osc", i_ichimoku_cloud_thickness),
    "ichimoku_chikou_gap": (ICHI, "osc", i_ichimoku_chikou_gap),
    "ichimoku_kijun_dist": (ICHI, "osc", i_ichimoku_kijun_dist),
    "ichimoku_cloud_dist": (ICHI, "osc", i_ichimoku_cloud_dist),
    "ichimoku_cloud_pos": (ICHI, "osc", i_ichimoku_cloud_pos),
    "ichimoku_future_gap": (ICHI, "osc", i_ichimoku_future_gap),
    "ttm_momentum": ({"length": (5, 60, 20, int)}, "osc", i_ttm_momentum),
    "ttm_squeeze": ({"bb_length": (5, 60, 20, int), "bb_mult": (1, 3.5, 2, float), "kc_length": (5, 60, 20, int),
                     "kc_mult": (0.5, 3, 1.5, float)}, "osc", i_ttm_squeeze),
    "ha_open": ({}, P, i_ha_open), "ha_close": ({}, P, i_ha_close),
    "ha_trend": ({"doji_pct": (0, 2, 0.05, float)}, "dir", i_ha_trend),
    "rel_volume": ({"period": (2, 100, 20, int)}, "osc", i_rel_volume),
    "ma_slope": ({"ma_type": (0, 2, 1, int), "period": (2, 250, 20, int), "lag": (1, 20, 1, int)}, "osc", i_ma_slope),
    "macd_slope": ({**MACD, "lag": (1, 20, 1, int)}, "osc", i_macd_slope),
    "vwap_dist": ({}, "osc", i_vwap_dist),
    "donchian_mid": ({"period": LEN}, P, i_donchian_mid),
    "donchian_pos": ({"period": LEN}, "osc", i_donchian_pos),
    "rsi": ({"period": (2, 50, 14, int)}, "osc", i_rsi),
    "rsi_slope": ({"period": (2, 50, 14, int), "lag": (1, 20, 1, int)}, "osc", i_rsi_slope),
    "rsi_accel": ({"period": (2, 50, 14, int), "lag": (1, 20, 1, int)}, "osc", i_rsi_accel),
    "stoch_k": ({"period": OSC, "smooth": (1, 10, 3, int)}, "osc", i_stoch_k),
    "stoch_d": ({"period": OSC, "smooth": (1, 10, 3, int), "d_smooth": (1, 10, 3, int)}, "osc", i_stoch_d),
    "stochrsi": ({"period": OSC}, "osc", i_stochrsi),
    "williams_r": ({"period": OSC}, "osc", i_williams_r),
    "cci": ({"period": (5, 100, 20, int)}, "osc", i_cci),
    "mfi": ({"period": OSC}, "osc", i_mfi),
    "roc": ({"period": (1, 120, 10, int)}, "osc", i_roc),
    "adx": ({"period": (5, 50, 14, int)}, "osc", i_adx),
    "plus_di": ({"period": (5, 50, 14, int)}, "osc", i_plus_di),
    "minus_di": ({"period": (5, 50, 14, int)}, "osc", i_minus_di),
    "aroon_up": ({"period": (5, 100, 25, int)}, "osc", i_aroon_up),
    "aroon_down": ({"period": (5, 100, 25, int)}, "osc", i_aroon_down),
    "aroon_osc": ({"period": (5, 100, 25, int)}, "osc", i_aroon_osc),
    "bb_pctb": ({"period": LEN, "mult": (0.5, 4, 2, float)}, "osc", i_bb_pctb),
    "bb_width": ({"period": LEN, "mult": (0.5, 4, 2, float)}, "osc", i_bb_width),
    "cmf": ({"period": (5, 60, 20, int)}, "osc", i_cmf),
    "atr": ({"period": (3, 50, 14, int)}, "other", i_atr),
    "atr_pct": ({"period": (3, 50, 14, int)}, "osc", i_atr_pct),
    "obv": ({}, "volume", i_obv),
    "obv_ema": ({"period": LEN}, "volume", i_obv_ema),
    "macd": (MACD, "osc", i_macd),
    "macd_signal": (MACD, "osc", i_macd_signal),
    "macd_hist": (MACD, "osc", i_macd_hist),
    "supertrend": ({"period": (3, 50, 10, int), "mult": (0.5, 6, 3, float)}, "dir", i_supertrend),
    **{f"pivot_{lv}": (PIV, P, _pivot_fn(lv)) for lv in PIVOT_LEVELS},
    "pivot_pos": (PIV, "osc", i_pivot_pos),
    "fib_level": ({**FIBP, "level": (0, 6, 4, int)}, P, i_fib_level),
    "fib_pos": (FIBP, "osc", i_fib_pos),
    "fib_move": ({"lookback": FIBP["lookback"], "session": FIBP["session"]}, "dir", i_fib_move),
}
