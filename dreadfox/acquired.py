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
    if low.startswith("adopted"):                       # the user's shares, adopted into the Fox's pool
        return MASTER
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
    """{"label", "master", "fox": {label: shares}, "user": shares} for one holding. "user" = shares the journal does
    not account for yet; shares adopted from the user (raid.adopt_user_shares) are in "fox" under MASTER, and still
    make the holding a Master acquisition when they are most of it."""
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
    if user + fox.get(MASTER, 0) > held / 2:
        return {"label": MASTER, "master": True, "fox": fox, "user": user}
    return {"label": max((k for k in fox if k != MASTER), key=fox.get, default=MASTER), "master": False, "fox": fox,
            "user": user}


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


def governing_key(sym: str, d: dict | None = None, open_trades: list | None = None) -> str:
    """The id of what manages a holding now (an enchanted item's GID, else "classic"), for explain()."""
    from dreadfox import gadgets
    d = d or gadgets.load()
    if open_trades is None:
        from dreadfox import gadget_exec
        open_trades = gadget_exec.open_trades()
    for t in open_trades:
        if t["symbol"] == sym:
            return t["gid"]
    for a in d["assign"].values():
        if a["symbol"] == sym and a["stage"] == "deployed":
            return a["gid"]
    return "classic"


SKILL_TEXT = {
    "classic": ("🦊 Fox Classic: the Fox's own rules",
                "The Fox runs these himself in his trading loops (not the item watcher). Four daily setups, any one "
                "can open a raid: dip-bounce (a dip below the 20-day high that turns up), breakout (a close above "
                "the recent range), trend pullback (a pullback to the rising 20-day average) and reversal (an "
                "oversold turn). Size comes from the War Council's sector budgets and the slots. Exits by Hunter's "
                "Patience: after a 1x ATR gain an ATR trailing stop follows the price, wider in a strong trend, never "
                "below cost (the Oath); no time stop while the trend is up. It is every ticker's default champion "
                "until an enchanted item beats it in a backtest on the same history."),
    "tide_harvest": ("Tide Harvest: dividend capture",
                     "For income ETFs: buy before the ex-dividend date to collect the dividend, keep it through the "
                     "ex-date, then sell by trailing stop once the price allows a sale above cost (the Oath), unless "
                     "the trend is strong enough to keep holding."),
    "scalper": ("⚡ Quick Strikes: short scalps",
                "In the strongest sectors of the day the watcher spots quick setups; the Fox buys a small position "
                "and places a limit sell a few percent above the fill at once. Day-trade limits and every guard "
                "apply."),
    "twilight_exit": ("Twilight Exit: leveraged ETFs before 18:00 MT",
                      "Leveraged and inverse ETFs that do not trade overnight are sold before the end of after-hours "
                      "(18:00 MT) when they are in profit, so they never sit through the night's decay and gaps."),
}


def explain(key: str, sym: str | None = None) -> str:
    """How an active strategy works, for the Inventory's hover popups: an enchanted item (GID) with its exact
    rules in plain words, the owl's explanation and its backtest evidence; or Fox Classic."""
    if key in SKILL_TEXT:
        t, body = SKILL_TEXT[key]
        return f"{t}\n\n{body}"
    from dreadfox import gadgets, kinds, recipes
    d = gadgets.load()
    rec = d["recipes"].get(key)
    if not rec:
        return key
    r = rec["recipe"]
    on = [a for a in d["assign"].values() if a["gid"] == key and a["stage"] in ("deployed", "live")]
    lines = [f"{kinds.icon(r.get('kind'), '✦')} {r.get('title') or r.get('name') or key}  ({kinds.name_of(r.get('kind'))}, {key})",
             "Deployed on " + (", ".join(a["symbol"] for a in on if a["stage"] == "deployed") or "no ticker right now")]
    if r.get("lore"):
        lines += ["", f"The owl's summary: {r['lore']}"]
    lines += ["", f"Exactly how it trades ({r.get('tf', '1d')} bars; the item watcher runs it in regular hours, "
                  "no Fox needed):"]
    entries = [x for x in recipes.parts(r) if not x[0].startswith("Exit")]
    for i, (role, tf, rule, words) in enumerate(entries):
        words = words.replace("all entry rules must hold at a bar's close; ", "")
        head = "BUY at a bar's close when" if i == 0 else "and"
        lines.append(f"  • {head}" + (f" [{tf} bars]" if tf != r.get("tf", "1d") else "") + f": {words}")
    for role, tf, rule, words in recipes.parts(r):
        if role.startswith("Exit"):
            words = words.replace("(not under the Oath)", "(never below cost while the Oath is sworn)")
            lines.append(f"  • SELL — {role[6:] if role.startswith('Exit: ') else role}: {words}")
    lines.append("  • Each buy at most 5% of HP; at most 3 item trades open at once; every guard and the Oath apply.")
    for a in on if not sym else [a for a in on if a["symbol"] == sym] or on:
        f, o = (a.get("backtest") or {}).get("full") or {}, (a.get("backtest") or {}).get("oos") or {}
        if f:
            lines += ["", f"Backtest on {a['symbol']} ({str(f.get('from', ''))[:10]} to {str(f.get('to', ''))[:10]}): "
                          f"{f.get('trades')} trades, {f.get('win_rate')}% won, return {f.get('total_return_pct')}% vs buy & "
                          f"hold {f.get('buy_hold_pct')}%, worst drop {f.get('max_drawdown_pct')}%; out-of-sample "
                          f"{o.get('trades')} trades, score {o.get('score')} (champion before: {(a.get('backtest') or {}).get('baseline_score')})"]
        cr = a.get("crowned") or {}
        if cr:
            lines.append(f"Crowned {str(cr.get('at', ''))[:10]} by {cr.get('by')}: {cr.get('why', '')}")
    return "\n".join(lines)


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
    out = [(f"{gadgets.title(g, d)} (deployed)", ", ".join(sorted(v)), g) for g, v in by_item.items()]
    out.append(("Fox Classic (his own rules)", f"{len([t for t in allow if t not in governed])} tickers without a deployed item",
                "classic"))
    from dreadfox import spells                         # the spells that trade, by their real switches
    if spells._get(c, "dividend_capture.enabled"):     # built-in skills now: read their code switches
        inc = sorted(t for t in allow if c["assets"][t].get("item_type") == "income_etf")
        out.append(("Tide Harvest (dividend capture)", ", ".join(inc) or "no income ETFs", "tide_harvest"))
    if spells._get(c, "scalping.enabled"):
        out.append(("⚡ Quick Strikes", "top-uptrend sectors, picked each day by the watcher", "scalper"))
    if spells.is_on("twilight_exit", c):
        lev = sorted(t for t in allow if c["assets"][t].get("leveraged") or c["assets"][t].get("inverse"))
        out.append(("Twilight Exit (leveraged before 18:00 MT)", ", ".join(lev) or "none", "twilight_exit"))
    if paper:
        out.append((f"Challengers waiting to be crowned ({sum(len(v) for v in paper.values())})",
                    ", ".join(sorted(s for v in paper.values() for s in v)), None))
    return out
