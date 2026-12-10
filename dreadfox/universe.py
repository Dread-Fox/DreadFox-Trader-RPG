"""Add tickers to the Fox's universe (the Sectors tab's Add box, and the Fox himself).

A new ticker is checked on Robinhood (it must exist and be tradable), classified (sector, item type,
leveraged / inverse, dividend: dreadfox/classify.py), written to universe.csv and config.assets with who added
it and why, its bars are saved to the archive (so the owl can hunt it), and its name is cached (so its
enchanted-item kind is known). It is TRADABLE right away when the classification is confident; an uncertain
one comes in with trading off and "needs review" until it is filed. The Fox may add as many as he needs, each
batch with a reason.

Filing (`sector`): the Fox or the user puts tickers into one of the universe's existing sectors (the ones already
catalogued; no new sectors from here). A ticker that came in "needs review" is then tradable, because its sector
has been decided; a ticker the user switched off stays off.

  .venv/bin/python -m dreadfox.universe add SYM [SYM ...] "why" [--sector "<Sector>"]
  .venv/bin/python -m dreadfox.universe sector "<Sector>" SYM [SYM ...] "why"
  .venv/bin/python -m dreadfox.universe sectors          the sectors tickers can be filed under
  .venv/bin/python -m dreadfox.universe list-added
"""
import csv
import json
import re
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
                bars.collect(syms_added, mark=False)
        except Exception as e:
            out["problems"].append(f"{step} not saved yet ({type(e).__name__}); the evening hunt will retry")
    if syms_added:
        from dreadfox import chat
        who = {"fox": "The Fox", "user": "You"}.get(by, by)
        chat.append("system", f"➕ {who} added {', '.join(_line(x) for x in out['added'])} to the universe"
                              + (f": {why.strip()}" if why.strip() else "") + ".", note=True)
    return out


def sectors(c: dict | None = None) -> list:
    """The catalogued sectors: every sector a universe ticker is filed under (Unclassified is not one)."""
    c = c or game.cfg()
    out = {s for a in c.get("assets", {}).values() for s in (a.get("sectors") or [])}
    out |= {r["Sector"].strip() for r in classify.universe_rows() if r.get("Sector")}
    return sorted(out - {"Unclassified", ""})


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower().replace("&", "and"))


def match_sector(name: str, c: dict | None = None) -> str | None:
    """'energy oil' -> 'Energy - Oil': the catalogued sector this name means, or None."""
    want = _norm(name)
    for s in sectors(c):
        if _norm(s) == want:
            return s
    return None


def set_sector(symbols: list, sector: str, why: str, by: str = "user") -> dict:
    """File tickers under one catalogued sector (universe.csv and config.assets). Returns {"moved": [{symbol, old,
    sector, tradable, was_review}], "problems": [...]}."""
    out = {"moved": [], "problems": []}
    if by == "fox" and not why.strip():
        out["problems"].append("give a reason for filing a ticker")
        return out
    c = json.loads(game.CONFIG.read_text())
    sec = match_sector(sector, c)
    if not sec:
        out["problems"].append(f"no sector called {sector!r}; the catalogued ones: {', '.join(sectors(c))}")
        return out
    syms = list(dict.fromkeys(s.strip().upper().lstrip("$") for s in symbols if s.strip()))
    rows = classify.universe_rows()
    by_sym = {r["Ticker"].strip().upper(): r for r in rows}
    status = {"fox": "Filed by the Fox", "user": "Filed by the user"}.get(by, f"Filed by {by}")
    for s in syms:
        a = c["assets"].get(s)
        if a is None:
            out["problems"].append(f"{s}: not in the universe (add it first)")
            continue
        old = (a.get("sectors") or ["Unclassified"])[0]
        r = by_sym.get(s)
        was_review = bool(r and "REVIEW" in (r.get("Status") or "").upper())
        a["sectors"] = [sec] + [x for x in (a.get("sectors") or []) if x not in (sec, old, "Unclassified")]
        if was_review:                                   # its sector is decided now: it may trade
            a["enabled"] = True
        a.pop("unknown", None)
        if r is None:
            r = {"Sector": sec, "Ticker": s, "Company_or_Fund": "", "Group": a.get("item_type", ""), "Status": status}
            rows.append(r)
            by_sym[s] = r
        else:
            r["Sector"], r["Status"] = sec, status
        out["moved"].append({"symbol": s, "old": old, "sector": sec, "tradable": bool(a.get("enabled", True)),
                             "was_review": was_review})
    if not out["moved"]:
        return out
    fields = list(rows[0].keys()) if rows else ["Sector", "Ticker", "Company_or_Fund", "Group", "Status"]
    tmp = classify.UNIVERSE.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(classify.UNIVERSE)
    game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    with (game.STATE / "config_changes.jsonl").open("a") as f:
        f.write(json.dumps({"ts": _now(), "by": by, "via": "universe sector", "path": "assets.*.sectors",
                            "new": {x["symbol"]: sec for x in out["moved"]}, "why": why}) + "\n")
    try:
        from dreadfox import chat
        who = {"fox": "The Fox", "user": "You"}.get(by, by)
        chat.append("system", f"🗂 {who} filed {', '.join(_moved_line(x) for x in out['moved'])}"
                              + (f": {why.strip()}" if why.strip() else "") + ".", note=True)
    except Exception:
        pass
    return out


def _moved_line(x: dict) -> str:
    t = f"{x['symbol']} under {x['sector']}" + (f" (was {x['old']})" if x["old"] != x["sector"] else "")
    if x["was_review"]:
        t += ", reviewed: tradable now"
    elif not x["tradable"]:
        t += ", still switched off"
    return t


def _line(x: dict) -> str:
    t = f"{x['symbol']} ({x['sector']}, {x['item_type']}{', leveraged' if x.get('leveraged') else ''}"
    return t + (", NEEDS REVIEW: trading off until you check it)" if x["review"] else ", tradable)")


def _by() -> str:
    import os
    return "fox" if os.environ.get("DREADFOX_WORKSHOP_SOURCE") == "fox" else "user"


def main(argv):
    argv = list(argv)
    if argv[:1] == ["sectors"]:
        print("\n".join(sectors()))
        return 0
    if argv[:1] == ["sector"] and len(argv) > 2:
        sec, rest = argv[1], argv[2:]
        why = rest[-1] if len(rest) > 1 and not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", rest[-1]) else ""
        syms = rest[:-1] if why else rest
        res = set_sector(syms, sec, why, by=_by())
        for x in res["moved"]:
            print("filed " + _moved_line(x))
        for p in res["problems"]:
            print("problem: " + p)
        return 0 if res["moved"] else 1
    sector = None
    if "--sector" in argv:
        i = argv.index("--sector")
        sector = argv[i + 1] if i + 1 < len(argv) else ""
        del argv[i:i + 2]
        if not match_sector(sector):
            print(f"problem: no sector called {sector!r}; the catalogued ones: {', '.join(sectors())}")
            return 1
    if argv[:1] == ["add"] and len(argv) > 1:
        by = _by()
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
        if sector and (res["added"] or res["already"]):
            filed = set_sector([x["symbol"] for x in res["added"]] + res["already"], sector, why or "filed on adding",
                               by=by)
            for x in filed["moved"]:
                print("filed " + _moved_line(x))
            res["problems"] += filed["problems"]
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
