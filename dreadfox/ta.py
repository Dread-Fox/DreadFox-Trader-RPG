"""Technical indicators as full series (one value per bar, None while warming up), for any timeframe.

The industry-standard set: moving averages (SMA, EMA, WMA), MACD, RSI, Stochastic, StochRSI,
Williams %R, CCI, MFI, ROC, ADX/+DI/-DI, Aroon, Parabolic SAR, Bollinger Bands (%B, bandwidth),
Keltner Channels, Donchian Channels, Ichimoku, OBV, Chaikin Money Flow, ATR, Supertrend, VWAP, volume.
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


def i_stoch_d(S, period, smooth):
    return sma(sma(_stoch_raw(S, period), smooth), 3)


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


def i_ichimoku_tenkan(S):
    return _mid(S, 9)


def i_ichimoku_kijun(S):
    return _mid(S, 26)


def i_ichimoku_span_a(S):
    t, k = _mid(S, 9), _mid(S, 26)
    a = [None if x is None or y is None else (x + y) / 2 for x, y in zip(t, k)]
    return [None] * 26 + a[:-26] if len(a) > 26 else [None] * len(a)


def i_ichimoku_span_b(S):
    b = _mid(S, 52)
    return [None] * 26 + b[:-26] if len(b) > 26 else [None] * len(b)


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


P, LEN = "price", (2, 250, 20, int)
IND = {
    "close": ({}, P, lambda S: S.c), "open": ({}, P, lambda S: S.o), "high": ({}, P, lambda S: S.h),
    "low": ({}, P, lambda S: S.l), "volume": ({}, "volume", lambda S: S.v),
    "volume_sma": ({"period": LEN}, "volume", lambda S, period: sma(S.v, period)),
    "sma": ({"period": (2, 250, 50, int)}, P, lambda S, period: sma(S.c, period)),
    "ema": ({"period": (2, 250, 20, int)}, P, lambda S, period: ema(S.c, period)),
    "wma": ({"period": (2, 100, 20, int)}, P, lambda S, period: wma(S.c, period)),
    "vwap": ({}, P, i_vwap),
    "bb_upper": ({"period": LEN, "mult": (1, 3.5, 2, float)}, P, i_bb_upper),
    "bb_middle": ({"period": LEN, "mult": (1, 3.5, 2, float)}, P, i_bb_middle),
    "bb_lower": ({"period": LEN, "mult": (1, 3.5, 2, float)}, P, i_bb_lower),
    "kc_upper": ({"period": LEN, "mult": (0.5, 4, 2, float)}, P, i_kc_upper),
    "kc_lower": ({"period": LEN, "mult": (0.5, 4, 2, float)}, P, i_kc_lower),
    "donchian_high": ({"period": LEN}, P, i_donchian_high),
    "donchian_low": ({"period": LEN}, P, i_donchian_low),
    "psar": ({"step": (0.01, 0.05, 0.02, float), "max_step": (0.1, 0.4, 0.2, float)}, P, i_psar),
    "ichimoku_tenkan": ({}, P, i_ichimoku_tenkan), "ichimoku_kijun": ({}, P, i_ichimoku_kijun),
    "ichimoku_span_a": ({}, P, i_ichimoku_span_a), "ichimoku_span_b": ({}, P, i_ichimoku_span_b),
    "rsi": ({"period": (2, 30, 14, int)}, "osc", i_rsi),
    "stoch_k": ({"period": (5, 30, 14, int), "smooth": (1, 5, 3, int)}, "osc", i_stoch_k),
    "stoch_d": ({"period": (5, 30, 14, int), "smooth": (1, 5, 3, int)}, "osc", i_stoch_d),
    "stochrsi": ({"period": (5, 30, 14, int)}, "osc", i_stochrsi),
    "williams_r": ({"period": (5, 30, 14, int)}, "osc", i_williams_r),
    "cci": ({"period": (10, 50, 20, int)}, "osc", i_cci),
    "mfi": ({"period": (5, 30, 14, int)}, "osc", i_mfi),
    "roc": ({"period": (2, 60, 10, int)}, "osc", i_roc),
    "adx": ({"period": (7, 30, 14, int)}, "osc", i_adx),
    "plus_di": ({"period": (7, 30, 14, int)}, "osc", i_plus_di),
    "minus_di": ({"period": (7, 30, 14, int)}, "osc", i_minus_di),
    "aroon_up": ({"period": (10, 50, 25, int)}, "osc", i_aroon_up),
    "aroon_down": ({"period": (10, 50, 25, int)}, "osc", i_aroon_down),
    "aroon_osc": ({"period": (10, 50, 25, int)}, "osc", i_aroon_osc),
    "bb_pctb": ({"period": LEN, "mult": (1, 3.5, 2, float)}, "osc", i_bb_pctb),
    "bb_width": ({"period": LEN, "mult": (1, 3.5, 2, float)}, "osc", i_bb_width),
    "cmf": ({"period": (10, 40, 20, int)}, "osc", i_cmf),
    "atr": ({"period": (5, 30, 14, int)}, "other", i_atr),
    "atr_pct": ({"period": (5, 30, 14, int)}, "osc", i_atr_pct),
    "obv": ({}, "volume", i_obv),
    "obv_ema": ({"period": LEN}, "volume", i_obv_ema),
    "macd": ({"fast": (3, 30, 12, int), "slow": (10, 80, 26, int), "signal": (3, 20, 9, int)}, "osc", i_macd),
    "macd_signal": ({"fast": (3, 30, 12, int), "slow": (10, 80, 26, int), "signal": (3, 20, 9, int)}, "osc", i_macd_signal),
    "macd_hist": ({"fast": (3, 30, 12, int), "slow": (10, 80, 26, int), "signal": (3, 20, 9, int)}, "osc", i_macd_hist),
    "supertrend": ({"period": (5, 30, 10, int), "mult": (1, 5, 3, float)}, "dir", i_supertrend),
}
