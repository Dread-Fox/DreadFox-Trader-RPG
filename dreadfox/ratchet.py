"""Oath of the Iron Purse: the watcher's automatic ratcheting stop (no AI involved).

For every position in the account it tracks the best price since the current cost basis.
Once that peak is +activate_pct over cost, it keeps a sell-stop at
cost x (1 + lock%), where lock% = max(min_lock_pct, peak% x ladder fraction), and only ever
raises it. All orders go through rh_individual.broker (guards + journal).

Stops are placed on whole shares only; a fractional remainder stays unprotected.
"""
import json
import math
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

from dreadfox import game, signals

ET = ZoneInfo("America/New_York")
RSTATE = game.STATE / "ratchet.json"


def _load() -> dict:
    return json.loads(RSTATE.read_text()) if RSTATE.exists() else {}


def update_peaks(st: dict, positions: dict, quotes: dict) -> dict:
    """Pure-ish: st {sym: {"cost", "peak"}}; resets a symbol's peak when its cost basis changes."""
    for sym in list(st):
        if sym not in positions:
            del st[sym]                                    # position closed
    for sym, p in positions.items():
        q = quotes.get(sym)
        cost = float(p.get("avg_cost") or 0)
        if not q or cost <= 0:
            continue
        rec = st.get(sym)
        if not rec or abs(rec["cost"] - cost) / cost > 0.001:
            rec = {"cost": cost, "peak": max(cost, q["price"])}
        rec["peak"] = max(rec["peak"], q["price"])
        st[sym] = rec
    return st


def target(rec: dict, ip: dict, th: dict | None, p: dict | None) -> dict:
    """Where the stop belongs: Hunter's Patience trend ATR trail, or the old ladder."""
    if ip.get("stop_mode", "ladder") == "trend_atr" and p is not None:
        return signals.trend_stop(rec["cost"], rec["peak"], th, p, ip)
    return signals.ratchet_stop(rec["cost"], rec["peak"], ip)


def wanted(st: dict, positions: dict, quotes: dict, current_stops: dict, ip: dict,
           trailing_qty: dict | None = None, health: dict | None = None, p: dict | None = None) -> list:
    """Pure: which stops to place/raise. current_stops {sym: highest open fixed stop or None};
    trailing_qty {sym: shares already in trailing-stop sells (not available to the ratchet)}."""
    trailing_qty = trailing_qty or {}
    out = []
    for sym, rec in st.items():
        q, pos = quotes.get(sym), positions.get(sym)
        if not q or not pos:
            continue
        tgt = target(rec, ip, (health or {}).get(sym), p)
        cur = current_stops.get(sym)
        if signals.needs_raise(cur, tgt, rec["cost"], q["price"], ip):
            qty = math.floor(float(pos["qty"])) - int(trailing_qty.get(sym, 0))
            if qty < 1:
                continue
            out.append({"symbol": sym, "qty": qty, "new_stop": tgt["stop"], "old_stop": cur,
                        "reason": tgt["reason"]})
    return out


def market_open(now: datetime | None = None) -> bool:
    now = (now or datetime.now(ET)).astimezone(ET)
    return now.weekday() < 5 and dtime(9, 30) <= now.time() <= dtime(16, 0)


def run(broker, positions: dict, quotes: dict, log=print) -> list:
    """Called by the watcher each poll. Returns the actions taken."""
    c = game.cfg()
    ip = c.get("iron_purse", {})
    st = update_peaks(_load(), positions, quotes)
    game.STATE.mkdir(exist_ok=True)
    RSTATE.write_text(json.dumps(st, indent=2))
    if not (ip.get("enabled") and ip.get("auto_ratchet")) or not market_open():
        return []
    p = c.get("patience") if c.get("patience", {}).get("enabled") else None
    health = {}
    if p is not None and ip.get("stop_mode") == "trend_atr":
        from dreadfox import indicators
        health = indicators.health_for(sorted(st), broker.rh, live={s: q["price"] for s, q in quotes.items()})
    candidates = [s for s, r in st.items() if target(r, ip, health.get(s), p)["active"]]
    if not candidates:
        return []
    stops, trailing = {}, {}
    for o in broker.open_orders():
        if o.get("side") != "sell":
            continue
        sym = broker._symbol(o["instrument"])
        if broker.is_trailing(o) or o.get("trigger") != "stop":
            # trailing stops and limit sells (e.g. Quick Strike targets) already hold these shares
            trailing[sym] = trailing.get(sym, 0) + int(float(o["quantity"]))
        elif o.get("stop_price"):
            stops[sym] = max(stops.get(sym) or 0, float(o["stop_price"]))
    done = []
    for a in wanted({s: st[s] for s in candidates}, positions, quotes, stops, ip, trailing, health, p):
        try:
            if a["old_stop"] is None:
                broker.place_stop(a["symbol"], a["qty"], a["new_stop"], f"Iron Purse ratchet: {a['reason']}")
            else:
                broker.raise_stop(a["symbol"], a["new_stop"], f"Iron Purse ratchet: {a['reason']}")
            log(f"ratchet: {a['symbol']} stop {a['old_stop']} -> {a['new_stop']} ({a['reason']})")
            done.append(a)
        except Exception as e:                            # guard refusals etc: log, never crash the watcher
            log(f"ratchet: {a['symbol']} not moved: {e}")
    return done
