"""Twilight Exit: close leveraged/inverse ETFs that don't trade 24h before the after-hours cutoff.

Applies to held tickers marked leveraged or inverse whose `trades_24h` is not true (unknown counts
as not 24h). Times are Mountain (config leveraged_exit):
  scale_out_start_mt .. cutoff - final_sweep   in profit: staggered limit sells above market
                                               (mid, ask, ask + half-spread), extended hours
  cutoff - final_sweep .. cutoff               in profit: one limit at the bid (walks down to the bid,
                                               never below cost: the Oath)
  cutoff - ask_minutes_before_cutoff           at a loss: ask the user (app buttons + phone);
                                               no reply = hold (the Oath wins)
"""
import json
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from dreadfox import game

MT = ZoneInfo("America/Denver")
STATE_F = game.STATE / "twilight.json"


def applies(sym: str, c: dict) -> bool:
    a = c.get("assets", {}).get(sym, {})
    return bool((a.get("leveraged") or a.get("inverse")) and a.get("trades_24h") is not True)


def _t(hhmm: str) -> dtime:
    h, m = map(int, hhmm.split(":"))
    return dtime(h, m)


def phase(now_mt: datetime, le: dict) -> str:
    """Pure: none / stage / sweep / closed for the current Mountain time."""
    if now_mt.weekday() >= 5:
        return "none"
    t = now_mt.time()
    cutoff = _t(le.get("cutoff_mt", "18:00"))
    sweep = (datetime.combine(now_mt.date(), cutoff) - timedelta(minutes=le.get("final_sweep_minutes", 10))).time()
    if _t(le.get("scale_out_start_mt", "14:00")) <= t < sweep:
        return "stage"
    if sweep <= t < cutoff:
        return "sweep"
    return "none"


def ladder(bid: float, ask: float, floor: float) -> list:
    """Pure: three staggered limit prices above the market (mid, ask, ask + half spread), none below floor."""
    mid = (bid + ask) / 2
    half = max(ask - mid, 0.01)
    return [round(max(p, floor), 2) for p in (mid, ask, ask + half)]


def split(qty: int, n: int = 3) -> list:
    base = [qty // n] * n
    for i in range(qty % n):
        base[i] += 1
    return [q for q in base if q > 0]


def run(broker, positions: dict, log=print) -> None:
    c = game.cfg()
    le = c.get("leveraged_exit", {})
    if not le.get("enabled"):
        return
    now = datetime.now(MT)
    ph = phase(now, le)
    syms = [s for s in positions if applies(s, c) and int(float(positions[s]["qty"])) >= 1]
    if ph == "none" or not syms:
        return
    from dreadfox import approvals, notify
    st = json.loads(STATE_F.read_text()) if STATE_F.exists() else {}
    day = now.date().isoformat()
    if st.get("day") != day:
        st = {"day": day, "staged": [], "swept": {}, "asked": []}
    quotes = {q["symbol"]: q for q in (broker.rh.get_quotes(syms) or []) if q}
    for s in syms:
        q = quotes.get(s) or {}
        bid, ask = float(q.get("bid_price") or 0), float(q.get("ask_price") or 0)
        if bid <= 0 or ask <= 0:
            continue
        qty = int(float(positions[s]["qty"]))
        cost = float(positions[s].get("avg_cost") or 0)
        floor = cost * (1 + le.get("min_gain_pct", 0.0) / 100)
        mid = (bid + ask) / 2
        in_profit = mid >= floor and cost > 0
        if in_profit and ph == "stage" and s not in st["staged"]:
            broker.cancel_sells(s)
            for q_, px in zip(split(qty), ladder(bid, ask, floor)):
                broker.limit_sell(s, q_, px, "Twilight Exit: staggered above market", extended=True, tif="gfd")
            st["staged"].append(s)
            log(f"twilight: staged {qty} {s} at {ladder(bid, ask, floor)}")
            notify.send("Twilight Exit", f"{s}: {qty} shares offered above market ({ladder(bid, ask, floor)}) "
                                         f"before the {le.get('cutoff_mt', '18:00')} MT cutoff.", "default", "sunset")
        elif in_profit and ph == "sweep" and st["swept"].get(s) != round(bid, 2):
            px = round(max(bid, floor), 2)                  # walk down to the bid, never below cost
            broker.cancel_sells(s)
            broker.limit_sell(s, qty, px, "Twilight Exit: final sweep toward the bid", extended=True, tif="gfd")
            st["swept"][s] = round(bid, 2)
            log(f"twilight: sweep {qty} {s} at {px}")
        elif not in_profit and le.get("ask_before_loss", True) and s not in st["asked"]:
            ask_at = (datetime.combine(now.date(), _t(le.get("cutoff_mt", "18:00")), MT)
                      - timedelta(minutes=le.get("ask_minutes_before_cutoff", 30)))
            if now >= ask_at:
                cutoff_utc = datetime.combine(now.date(), _t(le.get("cutoff_mt", "18:00")), MT).astimezone(timezone.utc)
                loss = (mid / cost - 1) * 100 if cost else 0.0
                approvals.request(s, qty, f"Twilight Exit: {s} is {loss:+.1f}% and can't be held 24h",
                                  expires_utc=cutoff_utc.isoformat())
                notify.send("Twilight Exit: your call", f"{s} is {loss:+.1f}% below cost before the cutoff. "
                                                        "Open the Dread Fox app to sell at a loss; if you don't, "
                                                        "it is held overnight (the Oath).", "high", "question")
                st["asked"].append(s)
    STATE_F.write_text(json.dumps(st, indent=1))
