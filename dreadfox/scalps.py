"""Quick Strikes: small daily scalps in the strongest uptrend sectors (Oath-compatible).

Pattern: in an uptrending stock, an intraday pullback to VWAP (the day's volume-weighted average
price) that is bought, with a limit sell at +take_profit_pct. Predictability is measured, not
assumed: the last N sessions of 5-minute bars are replayed and every VWAP pullback is checked for
whether the target was reached before the close (hit rate).

Exits keep the Oath: a scalp only ever exits at its profit target (limit sell). If the target isn't
reached by eod_cancel_et, the limit is cancelled and the shares become a normal holding (Hunter's
Patience manages them from there).

  python -m dreadfox.scalps scan        candidates + hit rates + which are ready now
"""
import json
import math
import sys
from datetime import datetime, time as dtime, timezone
from zoneinfo import ZoneInfo

from dreadfox import game

ET = ZoneInfo("America/New_York")
STATE_F = game.STATE / "scalps.json"


def vwap_series(day: list) -> list:
    pv = v = 0.0
    out = []
    for b in day:
        tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3
        vol = float(b.get("volume") or 0)
        pv, v = pv + tp * vol, v + vol
        out.append(pv / v if v else tp)
    return out


def replay_day(day: list, tp_pct: float, touch_pct: float, skip_bars: int = 6) -> dict:
    """VWAP pullbacks in one session and how many reached +tp_pct before the close.
    A pullback = a bar whose low comes within touch_pct of VWAP after the previous bar closed above it
    (after the first skip_bars bars, i.e. 30 minutes of 5-minute bars). Entry is taken at VWAP."""
    vw = vwap_series(day)
    touches = wins = 0
    armed = True
    for i in range(max(1, skip_bars), len(day)):
        prev_above = float(day[i - 1]["close"]) > vw[i - 1]
        if not armed:
            if float(day[i]["close"]) > vw[i] * (1 + tp_pct / 200):
                armed = True                                    # moved clearly back above: next touch counts
            continue
        if prev_above and float(day[i]["low"]) <= vw[i] * (1 + touch_pct / 100):
            touches += 1
            entry = vw[i]
            if any(float(b["high"]) >= entry * (1 + tp_pct / 100) for b in day[i + 1:]):
                wins += 1
            armed = False
    return {"touches": touches, "wins": wins}


def by_session(bars: list) -> dict:
    days = {}
    for b in bars:
        days.setdefault(b["begins_at"][:10], []).append(
            {"high": float(b["high_price"]), "low": float(b["low_price"]), "close": float(b["close_price"]),
             "volume": float(b.get("volume") or 0), "t": b["begins_at"]})
    return days


def evaluate(days: dict, today: str, live: float | None, sp: dict) -> dict:
    """Pure: hit rate over past sessions + whether a VWAP pullback is happening right now."""
    tp, touch = sp.get("take_profit_pct", 0.5), sp.get("vwap_touch_pct", 0.15)
    past = [d for k, d in sorted(days.items()) if k != today][-sp.get("lookback_days", 5):]
    t = w = 0
    for d in past:
        r = replay_day(d, tp, touch)
        t, w = t + r["touches"], w + r["wins"]
    hit = w / t if t else None
    out = {"touches": t, "wins": w, "hit_rate": round(hit, 2) if hit is not None else None, "ready": False}
    cur = days.get(today) or []
    if cur and live:
        vw = vwap_series(cur)
        rising = len(vw) >= 7 and vw[-1] > vw[-7]                # VWAP up over the last 30 minutes
        near = vw[-1] * (1 - 2 * touch / 100) <= live <= vw[-1] * (1 + touch / 100)
        from_above = float(cur[-1]["close"]) > vw[-1] or float(cur[-2]["close"]) > vw[-2] if len(cur) > 1 else False
        out.update({"vwap": round(vw[-1], 4), "live": live, "vwap_rising": rising,
                    "target": round(vw[-1] * (1 + tp / 100), 2)})
        out["ready"] = bool(rising and near and from_above and len(cur) > 6)
    return out


def scan(board: dict, rh, live: dict | None = None, held: set | None = None) -> dict:
    """Scalp candidates in the top uptrend sectors, with measured hit rates and live readiness."""
    c = game.cfg()
    sp = c.get("scalping", {}).get("start_profile", {})
    sc = c.get("scalping", {})
    top = [s for s, r in board["sectors"].items() if r.get("state") in ("leading", "strong")][:sc.get("top_sectors", 3)]
    cands = []
    for sym, r in board["tickers"].items():
        if r["sector"] not in top or r["trend"] not in ("up", "strong_up") or sym in (held or set()):
            continue                                            # held: a strike would blend the cost basis
        if sp.get("liquid_only", True) and (r["leveraged"] or r["inverse"] or r["last"] < sc.get("min_price", 5)):
            continue
        cands.append(sym)
    res = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "top_sectors": top, "candidates": {}}
    if cands:
        bars = []
        for i in range(0, len(cands), 20):
            bars += rh.get_stock_historicals(cands[i:i + 20], interval="5minute", span="week", bounds="regular") or []
        per = {}
        for b in bars:
            if b and b.get("close_price") and not b.get("interpolated"):
                per.setdefault(b["symbol"].upper(), []).append(b)
        today = datetime.now(ET).date().isoformat()
        for sym in cands:
            days = by_session(per.get(sym, []))
            avg_vol = sum(sum(x["volume"] for x in d) for d in days.values()) / max(1, len(days))
            if sp.get("liquid_only", True) and avg_vol < sc.get("min_avg_volume", 1_000_000):
                continue
            ev = evaluate(days, today, (live or {}).get(sym) or board["tickers"][sym]["last"], sp)
            qualifies = ev["hit_rate"] is not None and ev["touches"] >= sc.get("min_touches", 3) and \
                ev["hit_rate"] >= sc.get("min_hit_rate", 0.6)
            res["candidates"][sym] = {**ev, "sector": board["tickers"][sym]["sector"], "qualifies": qualifies,
                                      "ready": bool(qualifies and ev["ready"]), "avg_daily_volume": round(avg_vol)}
    game.STATE.mkdir(exist_ok=True)
    STATE_F.write_text(json.dumps(res, indent=1))
    return res


def today_count() -> int:
    d = datetime.now(ET).date().isoformat()
    return sum(1 for e in game.read_journal() if e["event"] == "scalp" and e.get("date") == d)


def size(price: float, hp: float, room: float, cap_room: float, bp: float, c: dict) -> int:
    sp = c.get("scalping", {}).get("start_profile", {})
    budget = min(hp * sp.get("max_pct_of_hp_per_scalp", 10) / 100, max(room, 0), max(cap_room, 0), max(bp, 0))
    return math.floor(budget / price) if price > 0 else 0


def plan_rows(c: dict, sheet_hp: float, budgets: dict, cap_room: float, bp: float, entries_allowed: bool,
              session: str) -> list:
    """Ready Quick Strikes (from the latest scalp scan) with size and blockers, for the plan."""
    sc = c.get("scalping", {})
    if not sc.get("enabled") or not STATE_F.exists():
        return []
    st = json.loads(STATE_F.read_text())
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(st["ts"])).total_seconds() / 60
    left = sc.get("start_profile", {}).get("max_scalps_per_day", 10) - today_count()
    out = []
    for sym, x in st["candidates"].items():
        if not x.get("qualifies"):
            continue
        price = x.get("live") or 0
        room = budgets.get(x["sector"], {}).get("room", 0.0)
        qty = size(price, sheet_hp, room, cap_room, bp, c) if price else 0
        blocked = None
        if not x.get("ready"):
            blocked = "not at a VWAP pullback right now"
        elif age > 10:
            blocked = f"scalp scan is {age:.0f} min old"
        elif left <= 0:
            blocked = "daily Quick Strike limit reached"
        elif qty < 1:
            blocked = "no budget room (sector budget, exposure ceiling or buying power)"
        act = "blocked" if blocked else ("quick_strike" if entries_allowed else "watch")
        out.append({"symbol": sym, "sector": x["sector"], "hit_rate": x["hit_rate"], "touches": x["touches"],
                    "vwap": x.get("vwap"), "target_pct": c["scalping"]["start_profile"].get("take_profit_pct", 0.5),
                    "qty": qty, "action": act, "blocked_by": blocked})
    return sorted(out, key=lambda r: -(r["hit_rate"] or 0))


def eod_release(broker, now: datetime | None = None, log=print) -> list:
    """After eod_cancel_et: cancel unfilled scalp take-profit limits; the shares become normal holdings."""
    c = game.cfg()
    now = (now or datetime.now(ET)).astimezone(ET)
    hh, mm = map(int, c.get("scalping", {}).get("eod_cancel_et", "15:50").split(":"))
    if now.weekday() >= 5 or now.time() < dtime(hh, mm) or now.time() > dtime(16, 30):
        return []
    today = now.date().isoformat()
    done = {e.get("sell_order_id") for e in game.read_journal() if e["event"] in ("scalp_held", "scalp_won")}
    out = []
    for e in game.read_journal():
        if e["event"] != "scalp" or e.get("date") != today or e.get("sell_order_id") in done:
            continue
        st = broker.order_status(e["sell_order_id"])
        if st.get("state") == "filled":
            game.append("scalp_won", symbol=e["symbol"], sell_order_id=e["sell_order_id"],
                        price=float(st.get("average_price") or e["target"]))
            continue
        broker.cancel(e["sell_order_id"], "Quick Strike target not reached by the close: keep as a holding")
        game.append("scalp_held", symbol=e["symbol"], sell_order_id=e["sell_order_id"], qty=e["qty"])
        from dreadfox import chat
        chat.append("fox", f"Quick Strike on {e['symbol']} didn't reach {e['target']} today; I keep the "
                           f"{e['qty']:g} shares as a holding (the Oath forbids selling them at a loss).", note=True)
        out.append(e["symbol"])
        log(f"scalp held: {e['symbol']}")
    return out


def main(argv):
    if argv[:1] == ["scan"]:
        from dreadfox import scanner
        import rh_individual.broker as broker
        broker.login()
        r = scan(scanner.load(), broker.rh)
        print(f"top sectors: {r['top_sectors'] or 'none in an uptrend'}")
        for s, x in sorted(r["candidates"].items(), key=lambda kv: -(kv[1]["hit_rate"] or 0)):
            print(f"  {s:5} hit {x['hit_rate']} ({x['wins']}/{x['touches']})  qualifies={x['qualifies']}  ready={x['ready']}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
