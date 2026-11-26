"""Daily raid plumbing: ingest data -> deterministic plan -> record actions.

  python -m dreadfox.raid ingest SNAPSHOT.json     validate connector data, update account/market state
  python -m dreadfox.raid plan                     what the rules say to do today (JSON)
  python -m dreadfox.raid record-open SYM QTY ENTRY STOP ORDER_ID [--rationale TEXT]
  python -m dreadfox.raid record-trailing TRADE_ID ORDER_ID
  python -m dreadfox.raid record-close TRADE_ID EXIT REASON [--rule-break TEXT]
  python -m dreadfox.raid open-raids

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
        decision = signals.manage(r, since, m["last"], s)
        manage.append({"trade_id": r["trade_id"], "symbol": sym, "qty": r["qty"],
                       "entry": r["entry"], "stop": r["stop"], **decision})

    entries = []
    raid_syms = {r["symbol"] for r in raids}
    slots = lim["max_open_positions"] - len({x for x in held if x in lim["allowlist"]})
    invested = sum(float(p["qty"]) * float(p["price"]) for p in acct["positions"])
    total = invested + float(acct["cash"])
    cap_room = total * lim.get("max_total_invested_pct", 100.0) / 100 - invested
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
            sig = signals.entry_signal(m["bars"], m["last"], s)
            row = {"symbol": sym, **sig}
            if sig["signal"]:
                sz = signals.size(m["last"], min(lim["max_dollars_per_order"], max(cap_room, 0.0)), bp)
                row.update({"size": sz, "action": "candidate" if sz["qty"] >= 1 and slots > 0 else "blocked",
                            "blocked_by": None if slots > 0 else "position cap"})
                if sz["qty"] < 1:
                    row["blocked_by"] = (sz["reason"] if cap_room > m["last"] else
                                         f"level cap: invested {invested / total:.0%} of HP vs max "
                                         f"{lim.get('max_total_invested_pct', 100):.0f}% at this level")
                if row["action"] == "candidate" and not entries_allowed:
                    row["action"] = "watch"
                    row["blocked_by"] = f"entries only in the preclose session (this is '{session}')"
            else:
                row["action"] = "no_setup"
            entries.append(row)
    return {"date": date.today().isoformat(), "session": session, "entries_allowed": entries_allowed,
            "status": game.status_line(sheet, c["start_hp"], color=False),
            "limits": lim, "buying_power": bp, "open_slots": max(0, slots),
            "invested_pct": round(invested / total * 100, 1) if total else 0, "cap_room": round(cap_room, 2),
            "manage": manage, "entries": entries}


def record_open(sym, qty, entry, stop, order_id, rationale=""):
    from rh_individual.local_settings import get as local
    acct = local("trading_account")
    tid = "R-" + uuid.uuid4().hex[:8]
    game.append("open", trade_id=tid, symbol=sym.upper(), sector=_sector(sym), qty=float(qty),
                entry=float(entry), stop=float(stop), order_id=order_id, account=acct,
                opened=date.today().isoformat(), rationale=rationale)
    game.sync()
    return tid


def _sector(sym):
    for sec, ts in game.compute(game.read_journal(), game.cfg())["grounds"].items():
        if sym.upper() in ts:
            return sec
    return ""


def main(argv):
    p = argparse.ArgumentParser(prog="dreadfox.raid")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest").add_argument("file")
    sub.add_parser("plan").add_argument("--session", default="preclose")
    sub.add_parser("open-raids")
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
        elif args.cmd == "open-raids":
            print(json.dumps(open_raids(), indent=2))
        elif args.cmd == "record-open":
            print(record_open(args.symbol, args.qty, args.entry, args.stop, args.order_id, args.rationale))
        elif args.cmd == "record-trailing":
            game.append("trail", trade_id=args.trade_id, order_id=args.order_id); game.sync()
        elif args.cmd == "record-close":
            o = next(r for r in open_raids() if r["trade_id"] == args.trade_id)
            r = signals.r_multiple(o["entry"], o["stop"], float(args.exit))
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
