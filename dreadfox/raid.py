"""Daily raid plumbing: ingest data -> deterministic plan -> record actions.

  python -m dreadfox.raid ingest SNAPSHOT.json     validate connector data, update account/market state
  python -m dreadfox.raid plan                     what the rules say to do today (JSON)
  python -m dreadfox.raid record-open SYM QTY ENTRY STOP ORDER_ID [--rationale TEXT]
  python -m dreadfox.raid record-trailing TRADE_ID ORDER_ID
  python -m dreadfox.raid record-close TRADE_ID EXIT REASON [--rule-break TEXT]
  python -m dreadfox.raid open-raids
  python -m dreadfox.raid council                  War Council: sector strength, weights and budgets
  python -m dreadfox.raid tilt SECTOR MULT REASON  Fox's tilt on a sector weight (within fox_tilt_range)

Snapshot format (written by the Fox from Robinhood connector results):
{
  "account": {"account": "<trading account>", "cash": 49.01, "buying_power": 49.01,
              "positions": [{"symbol": "AGQ", "qty": 100, "avg_cost": 28.52, "price": 29.21}]},
  "market": {"SYM": {"last": 12.34, "bars": [{"date": "2026-10-27", "open": .., "high": .., "low": .., "close": ..}]}},
  "notes": {"SYM": "earnings in 3 days"}            (optional, free text)
}
"""
import argparse
import json
import sys
import uuid
from datetime import date, datetime, timezone

from dreadfox import game, signals

STATE = game.STATE
MARKET = STATE / "market.json"
PRICES = STATE / "prices.json"
TILTS = STATE / "sector_tilt.json"


class SnapshotError(Exception):
    pass


def _validate_bars(sym, bars):
    prev = ""
    for b in bars:
        o, h, l, c = (float(b[k]) for k in ("open", "high", "low", "close"))
        if min(o, h, l, c) <= 0:
            raise SnapshotError(f"{sym} {b['date']}: non-positive price")
        if h < max(o, c, l) or l > min(o, c, h):
            raise SnapshotError(f"{sym} {b['date']}: high/low inconsistent {b}")
        if b["date"] <= prev:
            raise SnapshotError(f"{sym}: bars not in date order at {b['date']}")
        prev = b["date"]


def _norm_bar(b: dict) -> dict:
    """Accept the connector's raw bar format (begins_at/open_price/...) or the short one."""
    if "begins_at" in b:
        return {"date": b["begins_at"][:10], "open": float(b["open_price"]), "high": float(b["high_price"]),
                "low": float(b["low_price"]), "close": float(b["close_price"])}
    return {k: (b[k] if k == "date" else float(b[k])) for k in ("date", "open", "high", "low", "close")}


def ingest(snap: dict) -> dict:
    c = game.cfg()
    acct = snap["account"]
    from rh_individual.local_settings import get as local
    if acct.get("account") and acct["account"] != local("trading_account"):
        raise SnapshotError("snapshot is for a different account")
    market = {}
    for sym, m in snap.get("market", {}).items():
        sym = sym.upper()
        bars = sorted((_norm_bar(b) for b in m["bars"] if not b.get("interpolated")),
                      key=lambda b: b["date"])
        _validate_bars(sym, bars)
        last = float(m["last"])
        if last <= 0:
            raise SnapshotError(f"{sym}: bad last price")
        if bars and abs(last / float(bars[-1]["close"]) - 1) > 0.25:
            raise SnapshotError(f"{sym}: last {last} is >25% from last close {bars[-1]['close']}; recheck data")
        market[sym] = {"last": last, "bars": bars}
    acct = dict(acct)
    if "other_accounts" in snap:
        acct["other_accounts"] = snap["other_accounts"]
    if "buying_power" in acct:
        acct["buying_power_ts"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    saved = game.write_account(acct)
    MARKET.write_text(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                  "market": market, "notes": snap.get("notes", {})}, indent=2))
    prices = {p["symbol"]: float(p["price"]) for p in acct["positions"]}
    prices.update({s: m["last"] for s, m in market.items()})
    PRICES.write_text(json.dumps(prices, indent=2))
    out = game.sync()
    return {"account_total": saved["total_value"], "symbols": list(market),
            "level": out["sheet"]["level"], "health": out["sheet"]["health"]}


def open_raids() -> list:
    """Raids the Fox opened and has not closed, with trailing status."""
    events = game.read_journal()
    opens, trailing, closed = {}, set(), set()
    for e in events:
        if e["event"] == "open":
            opens[e["trade_id"]] = e
        elif e["event"] == "trail":
            trailing.add(e["trade_id"])
        elif e["event"] == "close":
            closed.add(e["trade_id"])
    return [{**o, "trailing": o["trade_id"] in trailing} for tid, o in opens.items() if tid not in closed]


def plan(session: str = "preclose") -> dict:
    c = game.cfg()
    entries_allowed = c.get("sessions", {}).get(session, {}).get("entries", session == "preclose")
    s = c["strategy"]
    out = game.sync()
    sheet, lim = out["sheet"], out["limits"]
    if not MARKET.exists():
        return {"error": "no market snapshot; run ingest first"}
    mk = json.loads(MARKET.read_text())["market"]
    acct = json.loads((STATE / "account.json").read_text())
    held = {p["symbol"]: float(p["qty"]) for p in acct["positions"]}
    bp = float(acct.get("buying_power", acct["cash"]))

    manage, raids = [], open_raids()
    for r in raids:
        sym = r["symbol"]
        if held.get(sym, 0) < float(r["qty"]):
            manage.append({"trade_id": r["trade_id"], "symbol": sym, "action": "reconcile",
                           "reason": f"account holds {held.get(sym, 0)} < raid qty {r['qty']}: "
                                     "stop likely filled (or shares sold); look up the order and record-close"})
            continue
        m = mk.get(sym)
        if not m:
            manage.append({"trade_id": r["trade_id"], "symbol": sym, "action": "need_data"})
            continue
        since = [b for b in m["bars"] if b["date"] > r["opened"]]
        decision = signals.manage(r, since, m["last"], s, c.get("iron_purse"))
        manage.append({"trade_id": r["trade_id"], "symbol": sym, "qty": r["qty"],
                       "entry": r["entry"], "stop": r["stop"], **decision})

    council = council_report(c, mk, acct)
    budgets = council["budgets"]
    entries = []
    raid_syms = {r["symbol"] for r in raids}
    invested = sum(float(p["qty"]) * float(p["price"]) for p in acct["positions"])
    total = invested + float(acct["cash"])
    cap_room = total * lim.get("max_total_invested_pct", 100.0) / 100 - invested
    slots = lim.get("slots", {})
    asset_slots = lim.get("asset_slots", {})
    if not lim["trading_allowed"]:
        entries.append({"action": "none", "reason": "critical health: no new raids"})
    else:
        for sym in lim["allowlist"]:
            if sym in raid_syms or sym in held:
                continue
            m = mk.get(sym)
            if not m:
                entries.append({"symbol": sym, "action": "need_data"})
                continue
            info = game.asset_info(sym, c)
            sig = signals.entry_signal(m["bars"], m["last"], s)
            row = {"symbol": sym, "sector": info["sector"], "element": info["element"], "slot": info["slot"], **sig}
            if lim.get("iron_purse"):
                row["stop"] = None
                row["stop_note"] = "Oath of the Iron Purse: no stop at entry; the ratchet places one at +" \
                                   f"{c['iron_purse']['activate_pct']}%"
            if not sig["signal"]:
                row["action"] = "no_setup"
                entries.append(row)
                continue
            b = budgets.get(info["sector"], {"room": 0.0, "weight": 0.0})
            sl = slots.get(asset_slots.get(sym, info["slot"]), {})
            budget = min(lim["max_dollars_per_order"], max(cap_room, 0.0), max(b["room"], 0.0))
            sz = signals.size(m["last"], budget, bp)
            row["size"] = sz
            row["sector_budget"] = b
            blocked = None
            if sl.get("full"):
                blocked = (f"encumbered: {info['slot']} slots {sl['used']}/{sl['cap']} "
                           f"({', '.join(sl.get('items', []))}); free one before adding another")
            elif b.get("weight", 0) <= 0:
                blocked = f"War Council: {info['sector']} has no weight (falling or below its 20-day trend)"
            elif cap_room < m["last"]:
                blocked = (f"exposure ceiling: invested {invested / total:.0%} of HP vs max "
                           f"{lim.get('max_total_invested_pct', 100):.0f}%")
            elif b["room"] < m["last"]:
                blocked = f"War Council: {info['sector']} budget used (${b['invested']:,.0f} of ${b['budget']:,.0f})"
            elif sz["qty"] < 1:
                blocked = sz["reason"]
            row["action"] = "blocked" if blocked else "candidate"
            row["blocked_by"] = blocked
            if row["action"] == "candidate" and not entries_allowed:
                row["action"] = "watch"
                row["blocked_by"] = f"entries only in the preclose/event sessions (this is '{session}')"
            entries.append(row)
    return {"date": date.today().isoformat(), "session": session, "entries_allowed": entries_allowed,
            "status": game.status_line(sheet, c["start_hp"], color=False),
            "limits": {k: v for k, v in lim.items() if k != "asset_slots"}, "buying_power": bp,
            "invested_pct": round(invested / total * 100, 1) if total else 0, "cap_room": round(cap_room, 2),
            "council": council["sectors"], "holdings": holdings_review(c, acct, budgets),
            "manage": manage, "entries": entries}


def _tilts() -> dict:
    return json.loads(TILTS.read_text()) if TILTS.exists() else {}


def council_report(c: dict, mk: dict, acct: dict) -> dict:
    """War Council: sector strength -> weights -> dollar budgets under the exposure ceiling."""
    sw = c.get("sector_weights", {})
    lb = sw.get("lookback_days", 20)
    strengths = {}
    for sym, a in c.get("assets", {}).items():
        if not a.get("enabled", True) or sym not in mk:
            continue
        if sw.get("exclude_leveraged_from_score", True) and (a.get("leveraged") or a.get("inverse")):
            continue
        sec = (a.get("sectors") or ["Unclassified"])[0]
        strengths.setdefault(sec, []).append(signals.sector_strength(mk[sym]["bars"], mk[sym]["last"], lb))
    tilts = {k: v["mult"] for k, v in _tilts().items()}
    rows = signals.council_weights(strengths, tilts)
    invested_by = {}
    for p in acct["positions"]:
        sec = game.asset_info(p["symbol"], c)["sector"]
        invested_by[sec] = invested_by.get(sec, 0.0) + float(p["qty"]) * float(p["price"])
    total = float(acct["cash"]) + sum(float(p["qty"]) * float(p["price"]) for p in acct["positions"])
    ceiling = total * c.get("exposure", {}).get("max_total_invested_pct", 100.0) / 100
    budgets = {}
    for sec in set(rows) | set(invested_by):
        w = rows.get(sec, {}).get("weight", 0.0)
        inv = invested_by.get(sec, 0.0)
        budgets[sec] = {"weight": w, "budget": round(ceiling * w, 2), "invested": round(inv, 2),
                        "room": round(ceiling * w - inv, 2), "scored": sec in rows}
    for sec, r in rows.items():
        r.update(budgets[sec])
        r["element"] = game.asset_info(next(t for t, a in c["assets"].items()
                                            if (a.get("sectors") or [""])[0] == sec), c)["element"]
    return {"sectors": dict(sorted(rows.items(), key=lambda x: -x[1]["weight"])), "budgets": budgets,
            "ceiling": round(ceiling, 2)}


def holdings_review(c: dict, acct: dict, budgets: dict) -> list:
    """Every position: element, slot, gain, Iron Purse ratchet target, and War Council rotation flags."""
    ip = c.get("iron_purse", {})
    trim = c.get("sector_weights", {}).get("overweight_trim_pct", 25.0)
    rstate = json.loads((STATE / "ratchet.json").read_text()) if (STATE / "ratchet.json").exists() else {}
    out = []
    for p in acct["positions"]:
        sym, cost, px = p["symbol"], float(p["avg_cost"]), float(p["price"])
        info = game.asset_info(sym, c)
        gain = (px / cost - 1) * 100 if cost else 0.0
        row = {"symbol": sym, "sector": info["sector"], "element": info["element"], "slot": info["slot"],
               "qty": p["qty"], "avg_cost": cost, "price": px, "gain_pct": round(gain, 2)}
        if ip.get("enabled"):
            peak = max(px, float(rstate.get(sym, {}).get("peak", 0)))
            row["ratchet"] = signals.ratchet_stop(cost, peak, ip)
        b = budgets.get(info["sector"], {})
        min_gain = ip.get("min_lock_pct", 0.5) if ip.get("enabled") else -1e9
        in_gain = gain >= min_gain
        stronger = sorted((sec for sec, x in budgets.items()
                           if sec != info["sector"] and x.get("weight", 0) > 0 and x.get("room", 0) > 0),
                          key=lambda sec: -budgets[sec]["weight"])
        if not b.get("scored"):
            row["council"] = f"unknown: no price history for {info['sector']} in this snapshot"
        elif b.get("weight", 0) <= 0 and stronger:
            row["council"] = ("rotate_out" if in_gain else "hold_weak") + \
                f": {info['sector']} is falling/below trend; stronger: {', '.join(stronger[:3])}"
        elif b.get("budget", 0) > 0 and b["invested"] > b["budget"] * (1 + trim / 100):
            row["council"] = ("trim" if in_gain else "hold_overweight") + \
                f": {info['sector']} ${b['invested']:,.0f} vs budget ${b['budget']:,.0f}"
        if ip.get("enabled") and row.get("council", "").startswith("hold_"):
            row["council"] += (f" (gain {gain:+.2f}% is below the Oath's +{min_gain}% minimum: "
                               "the Oath of the Iron Purse forbids selling)")
        out.append(row)
    return out


def tilt(sector: str, mult: float, reason: str) -> dict:
    c = game.cfg()
    lo, hi = c.get("sector_weights", {}).get("fox_tilt_range", [0.5, 1.5])
    if not lo <= mult <= hi:
        raise ValueError(f"tilt {mult} outside the allowed range {lo}..{hi}")
    if not reason.strip():
        raise ValueError("a tilt needs a reason")
    sectors = {(a.get("sectors") or [""])[0] for a in c["assets"].values()}
    if sector not in sectors:
        raise ValueError(f"unknown sector {sector!r}; known: {sorted(sectors)}")
    t = _tilts()
    if mult == 1.0:
        t.pop(sector, None)
    else:
        t[sector] = {"mult": mult, "reason": reason, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    TILTS.write_text(json.dumps(t, indent=2))
    game.append("tilt", sector=sector, mult=mult, reason=reason)
    return t


def record_open(sym, qty, entry, stop, order_id, rationale=""):
    stop = None if str(stop).lower() in ("none", "0", "", "-") else float(stop)   # Iron Purse: no stop at entry
    from rh_individual.local_settings import get as local
    acct = local("trading_account")
    tid = "R-" + uuid.uuid4().hex[:8]
    game.append("open", trade_id=tid, symbol=sym.upper(), sector=_sector(sym), qty=float(qty),
                entry=float(entry), stop=stop, order_id=order_id, account=acct,
                opened=date.today().isoformat(), rationale=rationale)
    game.sync()
    return tid


def _sector(sym):
    return game.asset_info(sym, game.cfg())["sector"]


def main(argv):
    p = argparse.ArgumentParser(prog="dreadfox.raid")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest").add_argument("file")
    sub.add_parser("plan").add_argument("--session", default="preclose")
    sub.add_parser("open-raids")
    sub.add_parser("council")
    tl = sub.add_parser("tilt"); tl.add_argument("sector"); tl.add_argument("mult", type=float); tl.add_argument("reason")
    o = sub.add_parser("record-open")
    for a in ("symbol", "qty", "entry", "stop", "order_id"):
        o.add_argument(a)
    o.add_argument("--rationale", default="")
    t = sub.add_parser("record-trailing"); t.add_argument("trade_id"); t.add_argument("order_id")
    cl = sub.add_parser("record-close")
    cl.add_argument("trade_id"); cl.add_argument("exit"); cl.add_argument("reason")
    cl.add_argument("--rule-break", action="append", default=[])
    sub.add_parser("run-start")
    args = p.parse_args(argv)
    try:
        if args.cmd == "ingest":
            print(json.dumps(ingest(json.loads(open(args.file).read())), indent=2))
        elif args.cmd == "plan":
            print(json.dumps(plan(args.session), indent=2))
        elif args.cmd == "council":
            mk = json.loads(MARKET.read_text())["market"]
            acct = json.loads((STATE / "account.json").read_text())
            print(json.dumps(council_report(game.cfg(), mk, acct), indent=2))
        elif args.cmd == "tilt":
            print(json.dumps(tilt(args.sector, args.mult, args.reason), indent=2))
        elif args.cmd == "open-raids":
            print(json.dumps(open_raids(), indent=2))
        elif args.cmd == "record-open":
            print(record_open(args.symbol, args.qty, args.entry, args.stop, args.order_id, args.rationale))
        elif args.cmd == "record-trailing":
            game.append("trail", trade_id=args.trade_id, order_id=args.order_id); game.sync()
        elif args.cmd == "record-close":
            o = next(r for r in open_raids() if r["trade_id"] == args.trade_id)
            stop_ref = o.get("stop") or o["entry"] * (1 - game.cfg()["strategy"]["initial_stop_pct"] / 100)
            r = signals.r_multiple(o["entry"], stop_ref, float(args.exit))
            game.append("close", trade_id=args.trade_id, exit=float(args.exit), reason=args.reason,
                        r=r, rule_breaks=args.rule_break)
            print(json.dumps({"trade_id": args.trade_id, "r": r}))
            game.sync()
        elif args.cmd == "run-start":
            game.append("run", date=date.today().isoformat()); game.sync()
    except (SnapshotError, KeyError, StopIteration, ValueError) as e:
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
