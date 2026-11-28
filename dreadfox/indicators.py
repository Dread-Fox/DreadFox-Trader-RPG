"""Technical indicators and trend health for positions the Fox holds (Hunter's Patience).

Pure functions over daily bars [{"high","low","close"}] oldest first, plus a cached fetch of
~3 months of daily bars per symbol through robin_stocks (the watcher and the plan share it).
Formulas follow the usual definitions (Wilder smoothing for ATR/ADX/RSI, Supertrend 10x3) and
were checked against Robinhood's own indicator values.
"""
import json
import time
from datetime import datetime, timezone

from dreadfox import game

CACHE = game.STATE / "trend_cache.json"


def ema(values: list, n: int) -> list:
    k = 2 / (n + 1)
    out, e = [], None
    for v in values:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def _wilder(values: list, n: int) -> list:
    out, s = [], None
    for i, v in enumerate(values):
        if i < n - 1:
            out.append(None)
            continue
        s = sum(values[:n]) / n if s is None else (s * (n - 1) + v) / n
        out.append(s)
    return out


def true_ranges(bars: list) -> list:
    tr = [float(bars[0]["high"]) - float(bars[0]["low"])]
    for p, b in zip(bars, bars[1:]):
        h, l, pc = float(b["high"]), float(b["low"]), float(p["close"])
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
    return tr


def atr(bars: list, n: int = 14) -> list:
    return _wilder(true_ranges(bars), n)


def rsi(closes: list, n: int = 14) -> float | None:
    if len(closes) <= n:
        return None
    gains = [max(0.0, b - a) for a, b in zip(closes, closes[1:])]
    losses = [max(0.0, a - b) for a, b in zip(closes, closes[1:])]
    ag, al = _wilder(gains, n)[-1], _wilder(losses, n)[-1]
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def macd_hist(closes: list, fast=12, slow=26, sig=9) -> float | None:
    if len(closes) < slow + sig:
        return None
    line = [a - b for a, b in zip(ema(closes, fast), ema(closes, slow))]
    return line[-1] - ema(line, sig)[-1]


def adx(bars: list, n: int = 14) -> float | None:
    if len(bars) < 2 * n + 1:
        return None
    pdm, ndm = [0.0], [0.0]
    for p, b in zip(bars, bars[1:]):
        up, dn = float(b["high"]) - float(p["high"]), float(p["low"]) - float(b["low"])
        pdm.append(up if up > dn and up > 0 else 0.0)
        ndm.append(dn if dn > up and dn > 0 else 0.0)
    tr = _wilder(true_ranges(bars), n)
    sp, sn = _wilder(pdm, n), _wilder(ndm, n)
    dx = []
    for t, a, b in zip(tr, sp, sn):
        if t is None or a is None or b is None or t == 0:
            dx.append(None)
            continue
        pdi, ndi = 100 * a / t, 100 * b / t
        dx.append(100 * abs(pdi - ndi) / (pdi + ndi) if pdi + ndi else 0.0)
    vals = [d for d in dx if d is not None]
    if len(vals) < n:
        return None
    return _wilder(vals, n)[-1]


def supertrend(bars: list, n: int = 10, mult: float = 3.0) -> dict | None:
    """Classic Supertrend: direction +1 (uptrend) / -1 (downtrend) and the flip level."""
    if len(bars) < n + 2:
        return None
    a = atr(bars, n)
    fu = fl = None
    direction, value = 1, None
    for i, b in enumerate(bars):
        if a[i] is None:
            continue
        h, l, c = float(b["high"]), float(b["low"]), float(b["close"])
        mid = (h + l) / 2
        bu, bl = mid + mult * a[i], mid - mult * a[i]
        pc = float(bars[i - 1]["close"]) if i else c
        fu = bu if fu is None or bu < fu or pc > fu else fu
        fl = bl if fl is None or bl > fl or pc < fl else fl
        if value is None:
            direction = 1 if c >= fl else -1
        elif direction == 1 and c < fl:
            direction = -1
        elif direction == -1 and c > fu:
            direction = 1
        value = fl if direction == 1 else fu
    return {"direction": direction, "value": round(value, 4)}


def trend_health(bars: list, p: dict) -> dict | None:
    """Classify a holding's daily trend: strong_up / up / weakening / down (needs ~60 bars)."""
    if len(bars) < 55:
        return None
    closes = [float(b["close"]) for b in bars]
    c = closes[-1]
    e20, e50 = ema(closes, 20)[-1], ema(closes, 50)[-1]
    st = supertrend(bars, 10, 3.0)
    ad, rs, mh = adx(bars, 14), rsi(closes, 14), macd_hist(closes)
    a = atr(bars, 14)[-1]
    if st["direction"] == 1:
        if c > e20 > e50 and (ad or 0) >= p.get("adx_strong", 25) and (mh or 0) > 0:
            label = "strong_up"
        elif c > e50 and e20 > e50:
            # still an uptrend during a normal pullback toward the 20-day EMA (MACD dips negative there;
            # it only matters for 'strong')
            label = "up"
        else:
            label = "weakening"
    else:
        label = "down"
    stretch = (c - e20) / a if a else 0.0
    return {"trend": label, "close": round(c, 4), "ema20": round(e20, 4), "ema50": round(e50, 4),
            "supertrend": st, "adx": round(ad, 1) if ad is not None else None,
            "rsi": round(rs, 1) if rs is not None else None, "macd_hist": round(mh, 4) if mh is not None else None,
            "atr": round(a, 4), "atr_pct": round(a / c * 100, 2) if c else None,
            "low": float(bars[-1]["low"]), "prev_close": closes[-2],
            "stretch_atr": round(stretch, 2)}


ARROW = {"strong_up": "⇈", "up": "↑", "weakening": "↘", "down": "↓"}


# ---------------- data (robin_stocks daily bars, cached) ----------------

def _bar(x: dict) -> dict:
    return {"date": x["begins_at"][:10], "open": float(x["open_price"]), "high": float(x["high_price"]),
            "low": float(x["low_price"]), "close": float(x["close_price"]), "volume": float(x.get("volume") or 0)}


def daily_bars(rh, symbol: str) -> list:
    return daily_bars_many(rh, [symbol]).get(symbol, [])


def daily_bars_many(rh, symbols: list, span: str = "year") -> dict:
    """~1 year of regular-session daily bars per symbol, fetched 20 symbols per call."""
    out = {}
    for i in range(0, len(symbols), 20):
        for x in rh.get_stock_historicals(symbols[i:i + 20], interval="day", span=span, bounds="regular") or []:
            if x and x.get("close_price") and not x.get("interpolated"):
                out.setdefault(x["symbol"].upper(), []).append(_bar(x))
    return out


def bars_for(symbols: list, rh=None, max_age_min: float = 60) -> dict:
    """Cached daily bars {sym: [bars]}; stale or missing symbols are refetched in batches."""
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    now = time.time()
    stale = [s for s in symbols if s not in cache or now - cache[s]["t"] > max_age_min * 60]
    if stale:
        if rh is None:
            import rh_individual.broker as broker
            broker.login()
            rh = broker.rh
        try:
            fresh = daily_bars_many(rh, stale)
            for s_ in stale:
                if fresh.get(s_):
                    cache[s_] = {"t": now, "bars": fresh[s_]}
            game.STATE.mkdir(exist_ok=True)
            CACHE.write_text(json.dumps(cache))
        except Exception:
            pass                                       # offline: serve what the cache has
    return {s: cache[s]["bars"] for s in symbols if s in cache}


def with_live(bars: list, price: float) -> list:
    """Copy of bars with today's bar updated (or added) for a live price."""
    bars = [dict(b) for b in bars]
    today = datetime.now(timezone.utc).date().isoformat()
    if bars and bars[-1]["date"] == today:
        b = bars[-1]
        b["close"], b["high"], b["low"] = price, max(b["high"], price), min(b["low"], price)
    else:
        bars.append({"date": today, "open": price, "high": price, "low": price, "close": price, "volume": 0.0})
    return bars


def health_for(symbols: list, rh=None, max_age_min: float = 60, live: dict | None = None) -> dict:
    """{sym: trend_health} for symbols (cached bars; `live` {sym: price} updates today's bar)."""
    p = game.cfg().get("patience", {})
    out = {}
    for s, bars in bars_for(symbols, rh, max_age_min).items():
        if live and s in live:
            bars = with_live(bars, live[s])
        th = trend_health(bars, p)
        if th:
            out[s] = th
    return out
