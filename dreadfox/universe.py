"""Add tickers to the Fox's universe (the Sectors tab's Add box, and the Fox himself).

A new ticker is checked on Robinhood (it must exist and be tradable), classified (sector, item type,
leveraged / inverse, dividend: dreadfox/classify.py), written to universe.csv and config.assets with who added
it and why, its bars are saved to the archive (so the owl can hunt it), and its name is cached (so its
enchanted-item kind is known). It is TRADABLE right away when the classification is confident; an uncertain
one comes in with trading off and "needs review" until you check it in the Sectors tab. The Fox may add at
most universe.fox_max_adds_per_day tickers a day (locked: yours).

  .venv/bin/python -m dreadfox.universe add SYM [SYM ...] "why"
  .venv/bin/python -m dreadfox.universe list-added
"""
import json
import sys
from datetime import date, datetime, timezone

from dreadfox import classify, game

KEYS = ("added_by", "added_why", "added_on")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_symbols(symbols: list) -> tuple[list, list]:
    """(valid, problems): each symbol must exist on Robinhood and be tradable."""
    import rh_individual.broker as broker
    broker.login()
    found = {}
    for i in range(0, len(symbols), 20):
        for x in broker.rh.get_instruments_by_symbols(symbols[i:i + 20]) or []:
            if x:
                found[x["symbol"].upper()] = x
    ok, bad = [], []
    for s in symbols:
        x = found.get(s)
        if not x:
            bad.append(f"{s}: not found on Robinhood")
        elif not x.get("tradeable", True) or x.get("state") not in (None, "active"):
            bad.append(f"{s}: not tradable on Robinhood ({x.get('state')})")
        else:
            ok.append(s)
    return ok, bad


def added_today(by: str) -> int:
    today = date.today().isoformat()
    return sum(1 for a in game.cfg().get("assets", {}).values() if a.get("added_by") == by and a.get("added_on") == today)


def add(symbols: list, why: str, by: str = "user") -> dict:
    """Add tickers to the universe. Returns {"added": [...], "already": [...], "problems": [...]}."""
    syms = []
    for s in symbols:
        s = s.strip().upper().lstrip("$")
        if s and s.replace(".", "").replace("-", "").isalnum() and s not in syms:
            syms.append(s)
    c = game.cfg()
    already = [s for s in syms if s in c.get("assets", {})]
    todo = [s for s in syms if s not in already]
    out = {"added": [], "already": already, "problems": []}
    if not todo:
        return out
    if by == "fox":
        if not why.strip():
            out["problems"].append("give a reason for adding a ticker")
            return out
        cap = int(c.get("universe", {}).get("fox_max_adds_per_day", 3))
        room = cap - added_today("fox")
        if room <= 0:
            out["problems"].append(f"daily limit reached ({cap} tickers a day); propose more in chat instead")
            return out
        if len(todo) > room:
            out["problems"].append(f"only {room} more today (limit {cap}): {', '.join(todo[room:])} not added")
            todo = todo[:room]
    todo, bad = _check_symbols(todo)
    out["problems"] += bad
    if not todo:
        return out
    rows = classify.add_to_universe(todo)
    c = json.loads(game.CONFIG.read_text())
    today = date.today().isoformat()
    for k in rows:
        a = c["assets"].get(k["symbol"])
        if a is None:
            continue
        a.update(added_by=by, added_why=why.strip()[:300], added_on=today)
        a["enabled"] = bool(k.get("confident"))          # tradable now if the classification is sure
        a.pop("auto", None)
        out["added"].append({"symbol": k["symbol"], "sector": k.get("sector"), "item_type": a.get("item_type"),
                             "leveraged": a.get("leveraged"), "inverse": a.get("inverse"),
                             "tradable": a["enabled"], "review": not k.get("confident"), "source": k.get("source")})
    game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    with (game.STATE / "config_changes.jsonl").open("a") as f:
        f.write(json.dumps({"ts": _now(), "by": by, "via": "universe add",
                            "path": "assets", "new": [x["symbol"] for x in out["added"]], "why": why}) + "\n")
    game.sync()
    syms_added = [x["symbol"] for x in out["added"]]
    for step in ("names", "bars"):                       # the owl can hunt it tonight; its item kind is known
        try:
            if step == "names":
                from dreadfox import kinds
                kinds.refresh_names(syms_added)
            else:
                from dreadfox import bars
                bars.collect(syms_added)
        except Exception as e:
            out["problems"].append(f"{step} not saved yet ({type(e).__name__}); the evening hunt will retry")
    if syms_added:
        from dreadfox import chat
        who = {"fox": "The Fox", "user": "You"}.get(by, by)
        chat.append("system", f"➕ {who} added {', '.join(_line(x) for x in out['added'])} to the universe"
                              + (f": {why.strip()}" if why.strip() else "") + ".", note=True)
    return out


def _line(x: dict) -> str:
    t = f"{x['symbol']} ({x['sector']}, {x['item_type']}{', leveraged' if x.get('leveraged') else ''}"
    return t + (", NEEDS REVIEW: trading off until you check it)" if x["review"] else ", tradable)")


def main(argv):
    if argv[:1] == ["add"] and len(argv) > 1:
        import os
        by = "fox" if os.environ.get("DREADFOX_WORKSHOP_SOURCE") == "fox" else "user"
        syms = [a for a in argv[1:-1]] if len(argv) > 2 else argv[1:]
        why = argv[-1] if len(argv) > 2 else ""
        if len(argv) > 2 and argv[-1].replace(".", "").replace("-", "").isalnum() and " " not in argv[-1] \
                and argv[-1].isupper():                  # no reason given: the last argument is a ticker too
            syms, why = argv[1:], ""
        res = add(syms, why, by=by)
        for x in res["added"]:
            print("added " + _line(x) + f" ← {x.get('source')}")
        for s in res["already"]:
            print(f"{s}: already in the universe")
        for p in res["problems"]:
            print("problem: " + p)
        return 0 if res["added"] or res["already"] else 1
    if argv[:1] == ["list-added"]:
        for t, a in sorted(game.cfg().get("assets", {}).items()):
            if a.get("added_by"):
                print(f"{t:6} {a.get('added_on')} by {a['added_by']}: {a.get('added_why', '')} "
                      f"({'tradable' if a.get('enabled') else 'trading off'})")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
