"""The Fox's preferred balance: the sector mix he would like, judged from the scanner's multi-timeframe view
(today, 1 week, 1 month, 3 months for every sector) together with the news, his holdings and his memory.

It is GUIDANCE, one input among many in a trading loop: it never places or blocks an order. The War Council's
budgets stay the hard limits. Each loop shows the preferred mix next to the actual one and the gaps; the Fox
updates it when he has a reason (always with a short why), and the forge reviews it each evening.

  .venv/bin/python -m dreadfox.balance show
  .venv/bin/python -m dreadfox.balance set "Income=40, Defense=30, Technology=20, Metals - Gold=10" "<why>"
  .venv/bin/python -m dreadfox.balance clear "<why>"
"""
import json
import os
import sys
from datetime import datetime, timezone

from dreadfox import game

FILE = game.STATE / "preferred_balance.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def sectors(c: dict | None = None) -> list:
    c = c or game.cfg()
    out = []
    for t, a in c.get("assets", {}).items():
        for s in a.get("sectors") or []:
            if s not in out:
                out.append(s)
    return sorted(out)


def parse(text: str, known: list) -> dict:
    """'Income=40, Defense=30' -> {sector: pct}, matched to known sector names (case-insensitive)."""
    lower = {k.lower(): k for k in known}
    out = {}
    for part in text.replace(";", ",").split(","):
        if not part.strip():
            continue
        if "=" not in part:
            raise ValueError(f"'{part.strip()}': write Sector=percent")
        name, val = part.rsplit("=", 1)
        name = name.strip()
        sec = lower.get(name.lower()) or next((k for k in known if k.lower().startswith(name.lower())), None)
        if not sec:
            raise ValueError(f"unknown sector '{name}' (sectors: {', '.join(known)})")
        out[sec] = out.get(sec, 0.0) + float(val.strip().rstrip("%"))
    if not out:
        raise ValueError("no sectors given")
    if any(v < 0 for v in out.values()):
        raise ValueError("percentages can't be negative")
    total = sum(out.values())
    return {k: round(v / total * 100, 1) for k, v in out.items()}       # normalised to 100%


def set_preferred(text: str, why: str, by: str = "fox") -> dict:
    if not why.strip():
        raise ValueError("give a short reason")
    rec = {"targets": parse(text, sectors()), "why": why.strip()[:400], "by": by, "set_at": _now()}
    FILE.write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    game.append("preferred_balance", targets=rec["targets"], why=rec["why"], by=by)
    return rec


def actual(c: dict | None = None, acct: dict | None = None) -> dict:
    """{sector: % of the invested value} of what is held now."""
    c = c or game.cfg()
    acct = acct or (json.loads(game.ACCOUNT.read_text()) if game.ACCOUNT.exists() else {"positions": []})
    vals = {}
    for p in acct.get("positions", []):
        v = float(p["qty"]) * float(p["price"])
        sec = game.asset_info(p["symbol"], c)["sector"]
        vals[sec] = vals.get(sec, 0.0) + v
    total = sum(vals.values())
    return {k: round(v / total * 100, 1) for k, v in sorted(vals.items(), key=lambda kv: -kv[1])} if total else {}


def view(c: dict | None = None) -> dict:
    """The sector picture: scanner multi-timeframe ranks + preferred vs actual mix and the gaps."""
    c = c or game.cfg()
    try:
        from dreadfox import scanner
        board = scanner.load(max_age_min=240)
    except Exception:
        board = {"sectors": {}}
    pref = load()
    act = actual(c)
    tg = pref.get("targets") or {}
    names = list(dict.fromkeys(list((board.get("sectors") or {}).keys()) + list(tg) + list(act)))
    rows = []
    for s in names:
        b = (board.get("sectors") or {}).get(s, {})
        rows.append({"sector": s, "state": b.get("state"), "mtf_rank": b.get("mtf_rank"), "tf": b.get("tf") or {},
                     "preferred": tg.get(s), "actual": act.get(s, 0.0),
                     "gap": None if s not in tg else round(tg[s] - act.get(s, 0.0), 1)})
    rows.sort(key=lambda r: r["mtf_rank"] or 99)
    return {"preferred": pref, "rows": rows, "benchmark": board.get("benchmark", "SPY"), "board_ts": board.get("ts")}


def md(c: dict | None = None) -> str:
    """For the Fox's prompt: one compact table."""
    v = view(c)
    p = v["preferred"]
    out = [f"_Guidance, one input among many (news, holdings, technicals, your items, the plan's orders). "
           f"Returns vs {v['benchmark']}; # = rank among sectors. Preferred mix: "
           + (f"set {str(p.get('set_at', ''))[:16]} by {p.get('by')}: {p.get('why', '')}_" if p else "not set yet_"),
           "", "| sector | state | today | 1 week | 1 month | 3 months | combined | preferred | actual | gap |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for r in v["rows"]:
        cell = lambda n: (f"{r['tf'][n]['rs']:+.1f}% #{r['tf'][n].get('rank', '-')}"
                          if (r["tf"].get(n) or {}).get("rs") is not None else "–")
        out.append(f"| {r['sector']} | {r['state'] or '–'} | {cell('1d')} | {cell('1w')} | {cell('1m')} | {cell('3m')} | "
                   f"#{r['mtf_rank'] or '–'} | {'–' if r['preferred'] is None else str(r['preferred']) + '%'} | "
                   f"{r['actual']}% | {'–' if r['gap'] is None else f'{r['gap']:+.1f}'} |")
    return "\n".join(out)


def main(argv):
    try:
        if argv[:1] == ["show"] or not argv:
            print(md())
        elif argv[:1] == ["set"] and len(argv) >= 3:
            by = "fox" if os.environ.get("DREADFOX_WORKSHOP_SOURCE") == "fox" else "user"
            r = set_preferred(argv[1], " ".join(argv[2:]), by)
            print("preferred balance: " + ", ".join(f"{k} {v}%" for k, v in r["targets"].items()))
        elif argv[:1] == ["clear"]:
            FILE.unlink(missing_ok=True)
            game.append("preferred_balance", targets={}, why=" ".join(argv[1:]), by="user")
            print("preferred balance cleared")
        else:
            print(__doc__)
            return 2
    except ValueError as e:
        print(f"error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
