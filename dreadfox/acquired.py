"""Who acquired each holding, and with which strategy (for the Inventory screen).

The Fox's shares are the ones his journal recorded him buying and not yet selling: raids (Fox Classic or an
enchanted item), Hunter's Patience adds, Quick Strikes and Tide Harvest buys. Everything else in a position was
bought by the user. If the user bought more than half of a position, it is a "(Master acquisition)"; otherwise
the strategy that bought the most of it names the holding.

  .venv/bin/python -m dreadfox.acquired
"""
import sys

from dreadfox import game

MASTER = "(Master acquisition)"
SETUPS = (("dip", "dip-bounce"), ("breakout", "breakout"), ("pullback", "trend pullback"), ("reversal", "reversal"))


def label_for(rationale: str = "", event: str = "open") -> str:
    r = (rationale or "").strip()
    low = r.lower()
    if r.startswith("gadget:"):
        try:
            from dreadfox import gadgets, kinds
            g = r.split()[0].split(":", 1)[1]
            rec = gadgets.load()["recipes"].get(g, {}).get("recipe", {})
            return f"{kinds.icon(rec.get('kind'), '✦')} {rec.get('title') or rec.get('name') or g}"
        except Exception:
            return r.split(" ", 1)[1] if " " in r else "an enchanted item"
    if event == "scalp" or "quick strike" in low:
        return "⚡ Quick Strike"
    if event == "pyramid_add":
        return "Hunter's Patience (add)"
    if low.startswith("tide harvest"):
        return "Tide Harvest"
    if "allocation" in low or "grandfathered" in low:
        return "Allocation buy (your OK)"
    for k, name in SETUPS:
        if k in low:
            return f"Fox Classic: {name}"
    return "Fox Classic"


def fox_lots(journal: list | None = None) -> dict:
    """{SYM: {label: shares}} the Fox bought and has not sold (raids, adds, scalps)."""
    journal = journal if journal is not None else game.read_journal()
    opens, closed, adds = {}, set(), []
    out = {}
    for e in journal:
        ev = e.get("event")
        if ev == "open":
            opens[e["trade_id"]] = e
        elif ev == "close":
            closed.add(e.get("trade_id"))
        elif ev == "pyramid_add":
            adds.append(e)
        elif ev == "scalp":
            out.setdefault(e["symbol"], {})
            lab = label_for(e.get("rationale", ""), "scalp")
            out[e["symbol"]][lab] = out[e["symbol"]].get(lab, 0) + float(e.get("qty") or 0)
        elif ev == "position_closed":
            out.pop(e.get("symbol"), None)
    for t, e in opens.items():
        if t in closed:
            continue
        lab = label_for(e.get("rationale", ""), "open")
        d = out.setdefault(e["symbol"], {})
        d[lab] = d.get(lab, 0) + float(e.get("qty") or 0)
    open_syms = {e["symbol"] for t, e in opens.items() if t not in closed}
    for e in adds:
        if e["symbol"] in open_syms:
            lab = label_for(e.get("rationale", ""), "pyramid_add")
            d = out.setdefault(e["symbol"], {})
            d[lab] = d.get(lab, 0) + float(e.get("qty") or 0)
    return out


def acquisition(sym: str, held_qty: float, lots: dict | None = None) -> dict:
    """{"label", "master", "fox": {label: shares}, "user": shares} for one holding."""
    lots = lots if lots is not None else fox_lots()
    held = float(held_qty or 0)
    fox = {k: v for k, v in (lots.get(sym) or {}).items() if v > 0}
    fox_total = min(held, sum(fox.values()))
    if fox and sum(fox.values()) > fox_total:            # some of the Fox's shares were sold since: scale down
        f = fox_total / sum(fox.values())
        fox = {k: v * f for k, v in fox.items()}
    user = max(0.0, held - fox_total)
    if held <= 0:
        return {"label": "", "master": False, "fox": fox, "user": 0.0}
    if user > held / 2:
        return {"label": MASTER, "master": True, "fox": fox, "user": user}
    return {"label": max(fox, key=fox.get), "master": False, "fox": fox, "user": user}


def main(argv):
    acct = game.sync()["sheet"].get("account") or {}
    lots = fox_lots()
    for p in acct.get("positions", []):
        a = acquisition(p["symbol"], p["qty"], lots)
        print(f"{p['symbol']:6} ×{p['qty']:g}  {a['label']:40} you {a['user']:g} · Fox "
              + (", ".join(f"{k} {v:g}" for k, v in a["fox"].items()) or "0"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


def governing(sym: str, d: dict | None = None, open_trades: list | None = None) -> str:
    """What manages a holding now: an enchanted item (open trade or deployed on it), else the Fox's own rules."""
    from dreadfox import gadgets
    d = d or gadgets.load()
    if open_trades is None:
        from dreadfox import gadget_exec
        open_trades = gadget_exec.open_trades()
    for t in open_trades:
        if t["symbol"] == sym:
            return f"{gadgets.title(t['gid'], d)} (its open trade)"
    for a in d["assign"].values():
        if a["symbol"] == sym and a["stage"] == "deployed":
            return f"{gadgets.title(a['gid'], d)} (deployed)"
    return "Fox Classic rules"


def active_strategies() -> list:
    """[(strategy, tickers text)] for the Inventory's Active strategies panel."""
    from dreadfox import gadgets
    c = game.cfg()
    d = gadgets.load()
    by_item, paper = {}, {}
    for a in d["assign"].values():
        if a["stage"] == "deployed":
            by_item.setdefault(a["gid"], []).append(a["symbol"])
        elif a["stage"] in ("candidate", "paper"):
            paper.setdefault(a["gid"], []).append(a["symbol"])
    allow = [t for t, a in c.get("assets", {}).items() if a.get("enabled", True) and not a.get("unknown")]
    governed = {s for v in by_item.values() for s in v}
    out = [(f"{gadgets.title(g, d)} (deployed)", ", ".join(sorted(v))) for g, v in by_item.items()]
    out.append(("Fox Classic (his own rules)", f"{len([t for t in allow if t not in governed])} tickers without a deployed item"))
    sk = c.get("skills", {})
    if sk.get("tide_harvest", {}).get("active"):
        inc = sorted(t for t in allow if c["assets"][t].get("item_type") == "income_etf")
        out.append(("Tide Harvest (dividend capture)", ", ".join(inc) or "no income ETFs"))
    if sk.get("scalper", {}).get("active"):
        out.append(("⚡ Quick Strikes", "top-uptrend sectors, picked each day by the watcher"))
    if sk.get("twilight_exit", {}).get("active"):
        lev = sorted(t for t in allow if c["assets"][t].get("leveraged") or c["assets"][t].get("inverse"))
        out.append(("Twilight Exit (leveraged before 18:00 MT)", ", ".join(lev) or "none"))
    if paper:
        out.append((f"Challengers waiting to be crowned ({sum(len(v) for v in paper.values())})",
                    ", ".join(sorted(s for v in paper.values() for s in v))))
    return out
