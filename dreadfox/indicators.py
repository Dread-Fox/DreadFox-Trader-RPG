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
        elif c > e20 and (mh or 0) >= 0:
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

def daily_bars(rh, symbol: str) -> list:
    h = rh.get_stock_historicals(symbol, interval="day", span="3month", bounds="regular") or []
    return [{"date": x["begins_at"][:10], "high": float(x["high_price"]), "low": float(x["low_price"]),
             "close": float(x["close_price"])} for x in h if x and x.get("close_price") and not x.get("interpolated")]


def health_for(symbols: list, rh=None, max_age_min: float = 60, live: dict | None = None) -> dict:
    """{sym: trend_health} for symbols; bars cached for max_age_min. `live` {sym: price} replaces
    the last close with the live price so intraday checks see today's move."""
    c = game.cfg()
    p = c.get("patience", {})
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    now = time.time()
    out = {}
    for s in symbols:
        ent = cache.get(s)
        if not ent or now - ent["t"] > max_age_min * 60:
            if rh is None:
                import rh_individual.broker as broker
                broker.login()
                rh = broker.rh
            try:
                ent = {"t": now, "bars": daily_bars(rh, s)}
                cache[s] = ent
            except Exception:
                if not ent:
                    continue
        bars = [dict(b) for b in ent["bars"]]
        if live and s in live and bars:
            today = datetime.now(timezone.utc).date().isoformat()
            if bars[-1]["date"] == today:
                b = bars[-1]
                b["close"] = live[s]
                b["high"], b["low"] = max(b["high"], live[s]), min(b["low"], live[s])
            else:
                bars.append({"date": today, "high": live[s], "low": live[s], "close": live[s]})
        th = trend_health(bars, p)
        if th:
            out[s] = th
    game.STATE.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(cache))
    return out
