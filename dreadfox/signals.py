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


def manage(trade: dict, bars_since_entry: list, last: float, s: dict) -> dict:
    """What to do with an open raid today.
    trade: {"entry", "stop", "trailing": bool, "opened": "YYYY-MM-DD"}
    bars_since_entry: completed daily bars after the entry day (oldest first)."""
    entry = float(trade["entry"])
    peak = max([float(b["high"]) for b in bars_since_entry] + [last, entry])
    gain_pct = (last - entry) / entry * 100
    peak_pct = (peak - entry) / entry * 100
    days_held = len(bars_since_entry) + 1          # today counts as a trading day held
    out = {"last": round(last, 2), "gain_pct": round(gain_pct, 2), "peak": round(peak, 2),
           "peak_pct": round(peak_pct, 2), "days_held": days_held}
    if trade.get("trailing"):
        return {**out, "action": "hold", "reason": "native trailing stop is working"}
    if peak_pct >= s["trail_trigger_pct"]:
        return {**out, "action": "switch_to_trailing", "trail_pct": s["trail_pct"],
                "reason": f"peak +{peak_pct:.2f}% reached the +{s['trail_trigger_pct']}% goal"}
    if days_held >= s["time_stop_days"]:
        return {**out, "action": "exit_time_stop",
                "reason": f"{days_held} trading days without reaching +{s['trail_trigger_pct']}%"}
    return {**out, "action": "hold", "reason": f"fixed stop at {trade['stop']}; waiting"}


def r_multiple(entry: float, stop: float, exit_: float) -> float:
    risk = entry - stop
    return round((exit_ - entry) / risk, 2) if risk > 0 else 0.0
