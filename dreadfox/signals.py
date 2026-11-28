"""Strategy math: deterministic, no I/O. The model judges; this computes.

bars: completed daily bars, oldest first: [{"date","open","high","low","close"}, ...]
last: current price (today's bar is still forming when the run happens, ~30 min before close)
"""
import math


def entry_signal(bars: list, last: float, s: dict) -> dict:
    """Dip ≥ dip_pct below the 20-day high AND today trading above yesterday's high."""
    if len(bars) < 21:
        return {"signal": False, "reason": f"need ≥21 completed bars, have {len(bars)}"}
    high20 = max(float(b["high"]) for b in bars[-20:])
    prev_high = float(bars[-1]["high"])
    dip_pct = (high20 - last) / high20 * 100
    dip_ok = dip_pct >= s["dip_pct_below_20d_high"]
    bounce_ok = last > prev_high if s.get("require_close_above_prior_high", True) else True
    stop = round(last * (1 - s["initial_stop_pct"] / 100), 2)
    return {
        "signal": dip_ok and bounce_ok,
        "high20": round(high20, 2), "prev_high": round(prev_high, 2), "last": round(last, 2),
        "dip_pct": round(dip_pct, 2), "dip_ok": dip_ok, "bounce_ok": bounce_ok,
        "entry": round(last, 2), "stop": stop,
        "trail_trigger": round(last * (1 + s["trail_trigger_pct"] / 100), 2),
        "reason": ("setup: dip + bounce" if dip_ok and bounce_ok else
                   ("no dip" if not dip_ok else "dip but no bounce above yesterday's high")),
    }


def size(last: float, max_dollars: float, buying_power: float) -> dict:
    budget = max(0.0, min(max_dollars, buying_power))
    qty = math.floor(budget / last) if last > 0 else 0
    return {"qty": qty, "budget": round(budget, 2), "cost": round(qty * last, 2),
            "reason": "ok" if qty >= 1 else f"not enough mana: ${budget:,.2f} < 1 share at ${last:,.2f}"}


# ---------------- Oath of the Iron Purse ----------------

def lock_fraction(peak_pct: float, ladder: list) -> float:
    """Share of the peak gain to lock, interpolated along the ladder [[gain_pct, fraction], ...]."""
    pts = sorted((float(g), float(f)) for g, f in ladder)
    if peak_pct <= pts[0][0]:
        return pts[0][1]
    for (g0, f0), (g1, f1) in zip(pts, pts[1:]):
        if peak_pct <= g1:
            return f0 + (f1 - f0) * (peak_pct - g0) / (g1 - g0)
    return pts[-1][1]


def ratchet_stop(cost: float, peak: float, ip: dict) -> dict:
    """Where the Iron Purse stop belongs for a position with this cost and best price so far.
    No stop until the peak gain reaches activate_pct; then lock max(min_lock_pct, peak% x fraction)."""
    peak_pct = (peak / cost - 1) * 100 if cost > 0 else 0.0
    if peak_pct < ip["activate_pct"]:
        return {"active": False, "peak_pct": round(peak_pct, 2), "stop": None,
                "reason": f"peak {peak_pct:+.2f}% < +{ip['activate_pct']}% activation: no stop (never sell at a loss)"}
    lock = max(ip.get("min_lock_pct", 0.5), peak_pct * lock_fraction(peak_pct, ip["lock_ladder"]))
    return {"active": True, "peak_pct": round(peak_pct, 2), "lock_pct": round(lock, 2),
            "stop": round(cost * (1 + lock / 100), 2),
            "reason": f"peak {peak_pct:+.2f}% → lock {lock:+.2f}% over cost"}


def needs_raise(current_stop, target: dict, cost: float, price: float, ip: dict) -> bool:
    """True when the ratchet target is meaningfully above the current stop and below the price."""
    if not target["active"] or target["stop"] >= price:
        return False
    if current_stop is None:
        return True
    return target["stop"] - float(current_stop) >= cost * ip.get("min_raise_pct", 0.5) / 100


def manage(trade: dict, bars_since_entry: list, last: float, s: dict, ip: dict | None = None,
           protected: bool = False) -> dict:
    """What to do with an open raid today.
    trade: {"entry", "stop", "trailing": bool, "opened": "YYYY-MM-DD"}
    bars_since_entry: completed daily bars after the entry day (oldest first).
    ip: the Iron Purse settings when the oath is on (else the classic Blood Price rules)."""
    entry = float(trade["entry"])
    peak = max([float(b["high"]) for b in bars_since_entry] + [last, entry])
    gain_pct = (last - entry) / entry * 100
    peak_pct = (peak - entry) / entry * 100
    days_held = len(bars_since_entry) + 1          # today counts as a trading day held
    out = {"last": round(last, 2), "gain_pct": round(gain_pct, 2), "peak": round(peak, 2),
           "peak_pct": round(peak_pct, 2), "days_held": days_held}
    if ip and ip.get("enabled"):
        tgt = ratchet_stop(entry, peak, ip)
        out["ratchet"] = tgt
        if tgt["active"] and needs_raise(trade.get("stop"), tgt, entry, last, ip):
            return {**out, "action": "hold" if ip.get("auto_ratchet") else "ratchet_stop",
                    "new_stop": tgt["stop"],
                    "reason": tgt["reason"] + (" (the watcher raises it)" if ip.get("auto_ratchet") else "")}
        if days_held >= s["time_stop_days"] and protected:
            return {**out, "action": "hold", "reason": "time stop skipped: Hunter's Patience protects an uptrend"}
        if days_held >= s["time_stop_days"]:
            if gain_pct > 0:
                return {**out, "action": "exit_time_stop",
                        "reason": f"{days_held} trading days; in gain {gain_pct:+.2f}% so the Oath allows the exit"}
            return {**out, "action": "hold",
                    "reason": f"time stop waived: {gain_pct:+.2f}% is a loss and the Oath of the Iron Purse forbids it"}
        return {**out, "action": "hold", "reason": tgt["reason"]}
    if trade.get("trailing"):
        return {**out, "action": "hold", "reason": "native trailing stop is working"}
    if peak_pct >= s["trail_trigger_pct"]:
        return {**out, "action": "switch_to_trailing", "trail_pct": s["trail_pct"],
                "reason": f"peak +{peak_pct:.2f}% reached the +{s['trail_trigger_pct']}% goal"}
    if days_held >= s["time_stop_days"] and not protected:
        return {**out, "action": "exit_time_stop",
                "reason": f"{days_held} trading days without reaching +{s['trail_trigger_pct']}%"}
    return {**out, "action": "hold", "reason": f"fixed stop at {trade['stop']}; waiting"}


def trend_stop(cost: float, peak: float, th: dict | None, p: dict, ip: dict) -> dict:
    """Hunter's Patience stop: once the best gain is >= activate_atr_mult x daily ATR%, trail at
    peak - k x daily ATR, k by trend (wide in strong trends, tight when weakening/down);
    never below cost x (1 + min_lock_pct) (the Oath). Only ever raised by the caller."""
    peak_pct = (peak / cost - 1) * 100 if cost > 0 else 0.0
    if not th:
        return {"active": False, "peak_pct": round(peak_pct, 2), "stop": None, "reason": "no trend data (need ~60 daily bars)"}
    act = p.get("activate_atr_mult", 1.0) * th["atr_pct"]
    if peak_pct < act:
        return {"active": False, "peak_pct": round(peak_pct, 2), "stop": None, "trend": th["trend"],
                "reason": f"peak {peak_pct:+.2f}% < {act:.2f}% (1x daily ATR): no stop yet, room to breathe"}
    k = p.get("k_by_trend", {}).get(th["trend"], 2.0)
    floor = cost * (1 + ip.get("min_lock_pct", 0.5) / 100)
    raw = peak - k * th["atr"]
    stop = max(floor, raw)
    return {"active": True, "peak_pct": round(peak_pct, 2), "stop": round(stop, 2), "trend": th["trend"], "k": k,
            "reason": f"{th['trend']} trend: peak {peak:.2f} - {k}x ATR {th['atr']:.2f}"
                      + (" (raised to the Oath floor)" if floor > raw else "")}


# ---------------- War Council: dynamic sector weights ----------------

def sector_strength(bars: list, last: float, lookback: int = 20) -> dict | None:
    """20-day return and whether price is above its 20-day average, for one ticker."""
    if len(bars) < lookback:
        return None
    closes = [float(b["close"]) for b in bars[-lookback:]]
    ret = (last / closes[0] - 1) * 100
    sma = sum(closes) / len(closes)
    return {"ret_pct": round(ret, 2), "above_sma": last > sma}


def council_weights(strengths: dict, tilts: dict | None = None) -> dict:
    """strengths: {sector: [ticker strength dicts]}. Score = mean 20d return x share above the 20d SMA
    (0 for sectors falling or below trend). Weights = scores x Fox tilt, normalised to 1."""
    tilts = tilts or {}
    rows = {}
    for sec, items in strengths.items():
        items = [x for x in items if x]
        if not items:
            continue
        ret = sum(x["ret_pct"] for x in items) / len(items)
        trend = sum(1 for x in items if x["above_sma"]) / len(items)
        score = max(0.0, ret) * trend
        rows[sec] = {"ret_pct": round(ret, 2), "trend": round(trend, 2), "score": round(score, 3),
                     "tilt": float(tilts.get(sec, 1.0))}
    total = sum(r["score"] * r["tilt"] for r in rows.values())
    for r in rows.values():
        r["weight"] = round(r["score"] * r["tilt"] / total, 4) if total > 0 else 0.0
    return rows


def council_from_scanner(sectors: dict, tilts: dict | None = None, min_weight: float = 0.10) -> dict:
    """War Council weights from the scanner's sector ranking: weight follows a positive uptrend
    score (x Fox tilt); sectors 'finding_support' get at least min_weight (support reversals);
    falling sectors get nothing. Weights sum to 1 (or 0 when nothing qualifies)."""
    tilts = tilts or {}
    floors = {s: min_weight for s, r in sectors.items() if r.get("state") == "finding_support"}
    pos = {s: max(0.0, r["score"]) * float(tilts.get(s, 1.0)) for s, r in sectors.items() if s not in floors}
    pos = {s: v for s, v in pos.items() if v > 0}
    room = max(0.0, 1.0 - sum(floors.values())) if pos else 0.0
    total = sum(pos.values())
    rows = {}
    for s, r in sectors.items():
        w = floors.get(s, 0.0) + (room * pos[s] / total if s in pos and total else 0.0)
        rows[s] = {"score": r["score"], "state": r.get("state"), "rank": r.get("rank"),
                   "tilt": float(tilts.get(s, 1.0)), "weight": round(w, 4),
                   "ret_pct": r.get("rs20"), "trend": r.get("uptrend_share")}
    if floors and not pos:                       # only support plays qualify: floors are the whole budget
        for s in floors:
            rows[s]["weight"] = round(min_weight, 4)
    return rows


# ---------------- ATR trailing stops ----------------

def atr_pct(bars: list, period: int = 14) -> float | None:
    """Average True Range over `period` days, as % of the last close (Wilder's true range, simple mean)."""
    if len(bars) < period + 1:
        return None
    trs = []
    for prev, b in zip(bars[-period - 1:-1], bars[-period:]):
        h, l, pc = float(b["high"]), float(b["low"]), float(prev["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    last = float(bars[-1]["close"])
    return round(sum(trs) / len(trs) / last * 100, 3) if last > 0 else None


def intraday_atr(rh, symbol: str, a: dict) -> float | None:
    """ATR % from robin_stocks intraday bars (config atr.interval/span/bounds, default hourly / 1 week)."""
    h = rh.get_stock_historicals(symbol, interval=a.get("interval", "hour"), span=a.get("span", "week"),
                                 bounds=a.get("bounds", "regular")) or []
    bars = [{"high": float(x["high_price"]), "low": float(x["low_price"]), "close": float(x["close_price"])}
            for x in h if x and x.get("close_price") and not x.get("interpolated")]
    return atr_pct(bars, a.get("period", 14))


def trail_pct(atr: float | None, price: float, cost: float, a: dict, oath: dict | None = None) -> dict:
    """Trailing-stop width: mult x ATR, clamped. Under the Oath it is narrowed so the worst fill
    (price x (1 - trail)) stays at least min_lock_pct above cost; if even min_trail_pct can't
    fit, there is no room yet ("wait")."""
    if atr is None:
        return {"trail_pct": None, "reason": f"no ATR (need {a.get('period', 14) + 1} {a.get('interval', 'hour')} bars)"}
    want = min(max(atr * a.get("trail_mult", 2.0), a.get("min_trail_pct", 1.5)), a.get("max_trail_pct", 15.0))
    out = {"atr_pct": round(atr, 2), "atr_trail_pct": round(want, 2)}
    if oath and oath.get("enabled"):
        floor = cost * (1 + oath.get("min_lock_pct", 0.5) / 100)
        room = (1 - floor / price) * 100 if price > 0 else 0.0
        if room < a.get("min_trail_pct_oath", 0.5):
            return {**out, "trail_pct": None, "oath_room_pct": round(room, 2),
                    "reason": f"Oath: price {price} leaves {room:.2f}% above the cost floor {floor:.2f}; wait"}
        if room < want:
            return {**out, "trail_pct": round(room, 2), "oath_room_pct": round(room, 2),
                    "reason": f"{want:.2f}% ({a.get('trail_mult', 2.0)}x ATR) narrowed to {room:.2f}% so the fill stays above cost"}
    return {**out, "trail_pct": round(want, 2),
            "reason": f"{a.get('trail_mult', 2.0)}x {a.get('interval', 'hour')} ATR {atr:.2f}%"}


# ---------------- the Warden's record ----------------

def judge_veto(ref: float, bars_after: list, s: dict, horizon: int) -> dict:
    """Would the vetoed raid have worked? Replays it as a classic raid from `ref`:
    goal (+trail_trigger_pct) before stop (-initial_stop_pct) = it would have worked (veto WRONG);
    stop first = veto RIGHT; same bar touches both = NEUTRAL; neither within `horizon` bars:
    close >= +1% WRONG, <= -1% RIGHT, else NEUTRAL. Fewer bars: PENDING."""
    goal = ref * (1 + s["trail_trigger_pct"] / 100)
    stop = ref * (1 - s["initial_stop_pct"] / 100)
    for i, b in enumerate(bars_after[:horizon], 1):
        hit_goal, hit_stop = float(b["high"]) >= goal, float(b["low"]) <= stop
        if hit_goal and hit_stop:
            return {"verdict": "neutral", "detail": f"day {i} touched both +goal and -stop"}
        if hit_goal:
            return {"verdict": "wrong", "detail": f"day {i} reached +{s['trail_trigger_pct']}%: the raid would have worked"}
        if hit_stop:
            return {"verdict": "right", "detail": f"day {i} fell to -{s['initial_stop_pct']}%: the raid would have failed"}
    if len(bars_after) < horizon:
        return {"verdict": "pending", "detail": f"{len(bars_after)}/{horizon} days seen"}
    chg = (float(bars_after[horizon - 1]["close"]) / ref - 1) * 100
    v = "wrong" if chg >= 1 else "right" if chg <= -1 else "neutral"
    return {"verdict": v, "detail": f"after {horizon} days {chg:+.2f}% (no goal, no stop)"}


def warden_level(xp: int, w: dict) -> dict:
    lv = 1
    for i, need in enumerate(w.get("level_xp", [0]), 1):
        if xp >= need:
            lv = i
    titles = w.get("titles", ["Warden"])
    return {"level": lv, "title": titles[min(lv, len(titles)) - 1]}


def r_multiple(entry: float, stop: float, exit_: float) -> float:
    risk = entry - stop
    return round((exit_ - entry) / risk, 2) if risk > 0 else 0.0
