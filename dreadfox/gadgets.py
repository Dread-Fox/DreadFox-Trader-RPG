"""Gadget library: the Warden's inventions, ticker by ticker, from backtest to the battlefield.

Stages of one gadget on one ticker (an "assignment"):
  candidate  a challenger waiting for the Fox's decision (bred and named, not yet crowned)
  live       the Fox CROWNED it: its backtest evidence cleared the bar against the ticker's champion (no paper
             trial); it is in his arsenal
  deployed   the Fox deployed it on the ticker; the gadget watcher (dreadfox/gadget_exec.py) trades it
             on its own, inside every broker guard, ward and the Oath, until the Fox recalls it
  retired    dropped (by the Fox or by you)

Champion: for each ticker, the best strategy found so far: Fox Classic (the Fox's own rules) until a saved
gadget beats it on the same stretch of history. The Fox keeps using each ticker's champion.

  .venv/bin/python -m dreadfox.gadgets list [stage]
  .venv/bin/python -m dreadfox.gadgets show GID
  .venv/bin/python -m dreadfox.gadgets champions
  .venv/bin/python -m dreadfox.gadgets catalog                   the Enchanted Items list: every crowned item, ON/off per ticker,
                                                                  with its current backtest on each ticker (edge vs the alternative)
  .venv/bin/python -m dreadfox.gadgets retest                    backtest every item on its tickers again now
  .venv/bin/python -m dreadfox.gadgets on|off GID SYM "why"      switch an item ON (deploy) / OFF (recall) for a ticker;
                                                                  one item ON per ticker (on ... --replace switches the other off)
  .venv/bin/python -m dreadfox.gadgets deploy GID SYM "why"     (the Fox: a live gadget goes to work)
  .venv/bin/python -m dreadfox.gadgets proven                    proven (crowned) items and the other tickers they fit
  .venv/bin/python -m dreadfox.gadgets use GID SYM "why"         use a proven item on another ticker (must fit)
  .venv/bin/python -m dreadfox.gadgets recall GID SYM "why"     (the Fox: stop it; open trades stay)
  .venv/bin/python -m dreadfox.gadgets crown GID SYM "why"      (the Fox: make it the ticker's champion and deploy it;
                                                                  needs the backtest evidence bar, no paper trial)
  .venv/bin/python -m dreadfox.gadgets retire|scrap GID SYM "why"
  .venv/bin/python -m dreadfox.gadgets notes-md                  (the Warden's notes for the Fox's prompt)
"""
import json
import sys
from datetime import date, datetime, timezone

from dreadfox import backtest, game, recipes

LIB = game.STATE / "gadgets.json"
NOTES = game.STATE / "warden" / "notes.json"
CHAMPS = game.STATE / "warden" / "champions.json"
RETEST = game.STATE / "warden" / "retest.json"
STAGES = ("deployed", "live", "paper", "candidate", "retired")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load() -> dict:
    try:
        d = json.loads(LIB.read_text())
    except (OSError, ValueError):
        d = {}
    d.setdefault("recipes", {})
    d.setdefault("assign", {})
    return d


def save(d: dict):
    LIB.parent.mkdir(parents=True, exist_ok=True)
    tmp = LIB.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(LIB)


def cfg() -> dict:
    g = game.cfg().get("gadgets", {})
    lv = g.get("live", {})
    return {"pct_of_hp": float(lv.get("pct_of_hp", 5)), "max_open": int(lv.get("max_open", 3)),
            "trade_hours": str(lv.get("trade_hours", "regular")),
            # an item's buy grows with its sector's War Council weight: x (weight / an equal share), kept in range
            "weight_scaling": bool(lv.get("weight_scaling", True)),
            "weight_mult_min": float(lv.get("weight_mult_min", 0.25)),
            "weight_mult_max": float(lv.get("weight_mult_max", 3.0))}


def key(g: str, sym: str) -> str:
    return f"{g}|{sym.upper()}"


def title(g: str, d: dict | None = None) -> str:
    r = (d or load())["recipes"].get(g, {}).get("recipe", {})
    return r.get("title") or r.get("name") or g


def _slim(m: dict) -> dict:
    return {k: m.get(k) for k in ("trades", "win_rate", "avg_trade_pct", "total_return_pct", "max_drawdown_pct",
                                  "exposure_pct", "buy_hold_pct", "score", "open", "from", "to")}


# ---------------- champions ----------------

def champions() -> dict:
    try:
        return json.loads(CHAMPS.read_text())
    except (OSError, ValueError):
        return {}


def _save_champs(c: dict):
    CHAMPS.parent.mkdir(parents=True, exist_ok=True)
    CHAMPS.write_text(json.dumps(c, indent=1))


def champion(sym: str) -> dict:
    return champions().get(sym.upper()) or {"gid": "classic", "title": "Fox Classic"}


def champion_recipe(sym: str) -> dict:
    ch = champion(sym)
    if ch["gid"] != "classic":
        r = load()["recipes"].get(ch["gid"], {}).get("recipe")
        if r:
            return r
    return backtest.fox_classic()


def evidence_bar(tf: str | None = None) -> tuple:
    """(beat_by, min_trades, min_oos_trades): what a strategy needs to take over a ticker (no paper trial).
    tf: the bars it trades on. Short charts see only weeks of history, so a good intraday strategy may make just 5
    or 7 trades: warden.study.min_trades_by_tf / min_oos_trades_by_tf lower the counts per bar size (a bar size not
    listed, and daily, use min_trades / min_oos_trades)."""
    c = game.cfg().get("warden", {}).get("study", {})
    mt, mo = int(c.get("min_trades", 10)), int(c.get("min_oos_trades", 3))
    tf = str(tf or "1d").split(":")[-1]
    mt = int((c.get("min_trades_by_tf") or {}).get(tf, mt))
    mo = int((c.get("min_oos_trades_by_tf") or {}).get(tf, mo))
    return float(c.get("beat_by", 5.0)), mt, mo


def bar_by_tf() -> dict:
    """{bar size: [min_trades, min_oos_trades]} for every bar size whose counts differ from daily's."""
    d = evidence_bar("1d")[1:]
    return {tf: list(evidence_bar(tf)[1:]) for tf in ("1m", "5m", "10m", "30m", "1h") if evidence_bar(tf)[1:] != d}


def bar_text() -> str:
    """The trade counts in words: 'at least 10 trades (3 out-of-sample); 5m: 5 (2) ...'."""
    _, mt, mo = evidence_bar("1d")
    by = bar_by_tf()
    return (f"≥{mt} trades ({mo} out-of-sample)"
            + ("; shorter charts: " + ", ".join(f"{tf} ≥{a} ({b})" for tf, (a, b) in by.items()) if by else ""))


def open_loss_limit() -> float:
    """A strategy whose trade is still open this far under water at the end of its backtest cannot be crowned
    (warden.study.max_open_loss_pct): under the Oath it would hold that loss instead of stopping out."""
    return float(game.cfg().get("warden", {}).get("study", {}).get("max_open_loss_pct", 10.0))


def open_loss(m: dict) -> float:
    return float(((m or {}).get("open") or {}).get("unrealized_pct", 0.0) or 0.0)


def shortfall(res: dict, tf: str | None = None) -> str:
    """Why a duel result does not qualify (empty if it does). tf: the challenger's bar size (else the duel's)."""
    beat_by, mt, mo = evidence_bar(tf or res.get("tf"))
    ch, cp = res.get("challenger") or {}, res.get("champion") or {}
    f, o = ch.get("full") or {}, ch.get("out_of_sample") or {}
    why = []
    if open_loss(f) < -open_loss_limit():
        why.append(f"a trade still open at {open_loss(f):+.1f}% (under the Oath it would not stop out; "
                   f"limit -{open_loss_limit():g}%)")
    if f.get("trades", 0) < mt:
        why.append(f"{f.get('trades', 0)}/{mt} trades")
    if o.get("trades", 0) < mo:
        why.append(f"{o.get('trades', 0)}/{mo} out-of-sample trades")
    if (o.get("score") or 0) <= 0:
        why.append("out-of-sample not positive")
    if cp and (f.get("score") or 0) - cp.get("full", {}).get("score", 0) < beat_by:
        why.append(f"score {f.get('score')} vs champion {cp['full'].get('score')}")
    elif cp and (o.get("score") or 0) <= cp.get("out_of_sample", {}).get("score", 0):
        why.append("not better out-of-sample than the champion")
    return "; ".join(why)


def live_budget(sym: str) -> float:
    """One item buy on this ticker as the watcher sizes it today: HP x pct_of_hp % x the War Council multiplier for
    its sector (1x when that can't be read). Both sides of a duel are replayed in dollars at this size."""
    try:
        hp = float(json.loads((game.STATE / "character_sheet.json").read_text())["hp"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0
    c = cfg()
    try:
        from dreadfox import gadget_exec
        mult = gadget_exec._weight_mult(sym, {}, c)[0]
    except Exception:
        mult = 1.0
    return hp * c.get("pct_of_hp", 5.0) / 100 * mult


def real_money(du: dict) -> dict | None:
    """The user's rule for the Warden's lab runs: replayed in dollars at today's item size on the same days, did the
    challenger make money, and more than the champion? Then the Warden hands it to the Fox's forge."""
    ch = ((du.get("challenger") or {}).get("full") or {}).get("real")
    if not ch:
        return None
    cp = ((du.get("champion") or {}).get("full") or {}).get("real") or {"dollars": 0.0, "trades": 0}
    return {"challenger": ch, "champion": cp, "budget": ch["budget"],
            "beats": ch["dollars"] > 0 and ch["dollars"] > cp["dollars"]}


def duel(challenger: dict, sym: str, data: dict | None = None, st: dict | None = None,
         champ_cache: dict | None = None, budget: float | None = None) -> dict:
    """Challenger vs the ticker's champion on the SAME stretch of history (the challenger's window).
    champ_cache: reuse the champion's result for (ticker, window) across many challengers.
    budget: also replay both in dollars at this buy size (full["real"]; real_money())."""
    data = data or backtest.data_for(sym)
    st = st or backtest.settings()
    ch = backtest.evaluate(challenger, data, st, budget=budget)
    if not ch:
        return {"challenger": None, "champion": None, "beats": False, "tf": challenger.get("tf", "1d")}
    since = ch["full"]["from"]
    ck = (sym, str(since)[:10], budget)
    if champ_cache is not None and ck in champ_cache:
        champ = champ_cache[ck]
    else:
        champ = backtest.evaluate(champion_recipe(sym), data, st, since=since, min_bars=3, budget=budget)
        if champ_cache is not None:
            champ_cache[ck] = champ
    if not champ:                                     # no fair comparison possible: no crown
        return {"challenger": ch, "champion": None, "beats": False, "since": since, "margin": None,
                "tf": challenger.get("tf", "1d")}
    beat_by, min_trades, min_oos = evidence_bar(challenger.get("tf"))
    b_full = champ["full"]["score"] if champ else 0.0
    b_oos = champ["out_of_sample"]["score"] if champ else 0.0
    beats = (open_loss(ch["full"]) >= -open_loss_limit()
             and ch["full"]["trades"] >= min_trades and ch["out_of_sample"]["trades"] >= min_oos
             and ch["full"]["score"] > 0 and ch["out_of_sample"]["score"] > 0
             and ch["full"]["score"] - b_full >= beat_by and ch["out_of_sample"]["score"] > b_oos)
    return {"challenger": ch, "champion": champ, "beats": beats, "since": since, "tf": challenger.get("tf", "1d"),
            "margin": round(ch["full"]["score"] - b_full, 2)}


def crown(sym: str, g: str, result: dict | None = None, pin_why: str | None = None):
    c = champions()
    c[sym.upper()] = {"gid": g, "title": title(g), "since": _now(),
                      "score": ((result or {}).get("challenger") or {}).get("full", {}).get("score")}
    if pin_why is not None:                           # the user's choice: automatic crowning leaves it alone
        c[sym.upper()]["pinned"] = {"by": "user", "at": _now(), "why": pin_why}
    _save_champs(c)
    game.append("champion", symbol=sym.upper(), gadget=g, pinned=pin_why is not None)


def pinned(sym: str) -> dict | None:
    """The user crowned this ticker's champion themselves: the forge's automatic crowning and re-checks skip it,
    and the Fox may not recall, retire or replace it (he tells the user instead)."""
    return champions().get(sym.upper(), {}).get("pinned")


def _guard_pin(g: str, sym: str, by: str, what: str):
    p = pinned(sym)
    if p and by != "user" and champion(sym)["gid"] == g:
        raise ValueError(f"{title(g)} on {sym.upper()} was crowned by the user (pinned {str(p.get('at', ''))[:10]}): "
                         f"only the user may {what} it. Tell the user why you think it should change.")


def open_trade(g: str, sym: str) -> dict | None:
    """The item's open trade on this ticker (from the item watcher's state), or None."""
    try:
        from dreadfox import gadget_exec
        return (json.loads(gadget_exec.STATE_F.read_text()).get(key(g, sym)) or {}).get("trade")
    except (OSError, ValueError):
        return None


def open_trade_words(g: str, sym: str, tr: dict, what: str) -> str:
    """what: switched off / retired / replaced / dethroned / taken over."""
    opened = str(tr.get("opened") or "")[:10]
    return (f"{title(g)} on {sym.upper()} has an open trade ({tr.get('qty', 0):g} shares from "
            f"{float(tr.get('entry', 0)):.2f}" + (f", opened {opened}" if opened else "") + "): it stays ON until "
            f"its own sell rules close it (the user's rule, 2026-12-07), so it can't be {what} now. Try again after "
            "that exit, or tell the user why you think it should change sooner.")


def _guard_open(g: str, sym: str, by: str, what: str):
    """An item that opened a position keeps working until its own sell rules close it: the Fox (or a rule) may not
    switch it off, retire, replace or dethrone it before then. The user may."""
    if by == "user":
        return
    tr = open_trade(g, sym)
    if tr:
        raise ValueError(open_trade_words(g, sym, tr, what))


# ---------------- library ----------------

def add_recipe(recipe: dict, by: str = "warden") -> str:
    r = recipes.validate(recipe)
    g = recipes.gid(r)
    d = load()
    if g in d["recipes"]:
        for k in ("title", "kind", "lore", "name"):
            if r.get(k):
                d["recipes"][g]["recipe"][k] = r[k]
    else:
        d["recipes"][g] = {"recipe": r, "by": by, "created": _now()}
    save(d)
    return g


def add_candidate(g: str, sym: str, duel_result: dict, study: str) -> dict:
    """Record a gadget's backtest on a ticker (its tournament against the champion)."""
    d = load()
    k = key(g, sym)
    a = d["assign"].get(k) or {"gid": g, "symbol": sym.upper(), "stage": "candidate", "since": _now()}
    ch, champ = duel_result.get("challenger") or {}, duel_result.get("champion") or {}
    a["backtest"] = {"full": _slim(ch.get("full", {})), "oos": _slim(ch.get("out_of_sample", {})),
                     "baseline_score": champ.get("full", {}).get("score"),
                     "baseline_oos_score": champ.get("out_of_sample", {}).get("score"),
                     "champion": champion(sym)["gid"], "beats": duel_result.get("beats"), "study": study, "ts": _now()}
    d["assign"][k] = a
    save(d)
    return a                                            # nothing takes over by itself: the Fox (or you) crowns


def retire(g: str, sym: str, why: str = "", by: str = "fox") -> dict:
    _guard_pin(g, sym, by, "retire")
    _guard_open(g, sym, by, "retired")
    d = load()
    a = d["assign"].get(key(g, sym))
    if not a:
        raise ValueError(f"no {g} on {sym.upper()}")
    was = a["stage"]
    a.update(stage="retired", since=_now(), retired={"from": was, "why": why, "by": by})
    save(d)
    if champion(sym)["gid"] == g:                       # the crown goes back to Fox Classic
        c = champions()
        c.pop(sym.upper(), None)
        _save_champs(c)
    game.append("gadget_retired", gadget=g, symbol=sym.upper(), was="live" if was in ("live", "deployed") else was,
                why=why, by=by)
    return a


def on_ticker(sym: str, d: dict | None = None) -> dict | None:
    """The enchanted item switched ON (deployed) on a ticker, if any. Only one item trades a ticker at a time."""
    d = d or load()
    return next((a for a in d["assign"].values() if a["symbol"] == sym.upper() and a["stage"] == "deployed"), None)


def target_why(sym: str) -> str | None:
    """Why the Fox is targeting this ticker now (raid.targets), "" when he is not, None when it cannot be told."""
    try:
        from dreadfox import raid
        t = raid.targets()
    except Exception:
        return None
    if t is None:
        return None
    return t["tickers"].get(sym.upper(), "")


def _target_guard(sym: str, by: str, d: dict | None = None):
    """The Fox puts items to work only on tickers he is targeting by his own logic (the user's rule, 2026-12-02:
    no crowd of items fighting for mana). The user's own switches are not limited."""
    if by == "user":
        return
    why = target_why(sym)
    if why == "":
        try:
            from dreadfox import raid
            funded = ", ".join(f"{s} {w:.0%}" for s, w in (raid.targets() or {}).get("funded", {}).items())
        except Exception:
            funded = "?"
        raise ValueError(f"{sym.upper()} is not a ticker you are targeting now: its sector has no War Council budget "
                         f"(funded: {funded or 'none'}) and you hold no shares of your own. Items only work where "
                         "you are targeting; it stays in the arsenal (OFF).")


def off_target(d: dict | None = None) -> list:
    """ON items on tickers the Fox is not targeting now (candidates to put away), except those the user switched
    on or pinned. [{gid, symbol, title, open_trade}]; [] when the targets cannot be read."""
    try:
        from dreadfox import raid
        t = raid.targets()
    except Exception:
        t = None
    if t is None:
        return []
    d = d or load()
    champs = champions()
    out = []
    for a in d["assign"].values():
        if a["stage"] != "deployed" or a["symbol"] in t["tickers"]:
            continue
        if (a.get("deployed") or {}).get("by") == "user" or (champs.get(a["symbol"], {}).get("gid") == a["gid"]
                                                             and champs[a["symbol"]].get("pinned")):
            continue
        out.append({"gid": a["gid"], "symbol": a["symbol"], "title": title(a["gid"], d)})
    return sorted(out, key=lambda x: x["symbol"])


def targets_md() -> str:
    """`items targets`: where the Fox's items may work now, and which ON items to put away."""
    from dreadfox import raid
    t = raid.targets()
    if t is None:
        return "The War Council cannot be read yet (no market snapshot): run `raid ingest` / a session first."
    d = load()
    lines = ["# Where your enchanted items may work (your targets now)",
             "Funded sectors (War Council): " + (", ".join(f"{s} {w:.0%}" for s, w in t["funded"].items()) or "none"),
             "Target tickers: " + (", ".join(f"{s}" for s in t["tickers"]) or "none")]
    own = [f"{s} ({w})" for s, w in t["tickers"].items() if "shares of your own" in w]
    if own:
        lines.append("Targets because you hold them: " + ", ".join(own))
    off = off_target(d)
    lines.append("")
    if off:
        lines.append(f"## Put away ({len(off)} ON items on tickers you are not targeting)")
        lines += [f"- {x['symbol']}: {x['title']} ({x['gid']}): `.venv/bin/python -m dreadfox.items recall "
                  f"{x['gid']} {x['symbol']} \"not a target: <why>\"` (an open trade stays managed until it exits)"
                  for x in off]
    else:
        lines.append("## Put away: none (every ON item works on a target ticker)")
    can = []
    for sym in t["tickers"]:
        if on_ticker(sym, d):
            continue
        ch = champions().get(sym) or {}
        a = d["assign"].get(key(ch.get("gid", ""), sym)) if ch.get("gid") not in (None, "classic") else None
        if a and a["stage"] == "live" and not a.get("user_off"):
            can.append(f"- {sym}: its champion {title(a['gid'], d)} ({a['gid']}) is OFF: `items deploy {a['gid']} {sym} "
                       "\"<why>\"`")
    lines.append("")
    lines.append("## Target tickers with no item ON whose champion item is in the arsenal" if can else
                 "## Target tickers with an OFF champion item: none")
    lines += can
    lines.append("\nKeep only the items that serve your plan ON: each ON item spends mana (buying power) on its own.")
    return "\n".join(lines)


def deploy(g: str, sym: str, why: str = "", by: str = "fox", replace: bool = False) -> dict:
    """Switch an item ON for a ticker: the item watcher trades it there. Only one item is ON per ticker: another
    item ON there makes this fail unless replace=True (that one is switched off first). An item the user switched
    off stays off for the Fox: only the user switches it back on."""
    sym = sym.upper()
    d = load()
    a = d["assign"].get(key(g, sym))
    if not a or a["stage"] not in ("live", "deployed"):
        raise ValueError(f"{g} on {sym} is not crowned there (crown it first: workshop crown {g} {sym})")
    off = a.get("user_off")
    if off and by != "user" and a["stage"] != "deployed":
        raise ValueError(f"{title(g, d)} on {sym} was switched OFF by the user ({str(off.get('at', ''))[:10]}: "
                         f"{off.get('why', '')}): only the user may switch it back on. Tell the user why you think "
                         "it should trade again.")
    if a["stage"] != "deployed":
        _target_guard(sym, by, d)
    other = on_ticker(sym, d)
    if other and other["gid"] != g:
        if not replace:
            raise ValueError(f"{title(other['gid'], d)} ({other['gid']}) is already ON for {sym}: one item per ticker. "
                             f"Switch it off first, or replace it.")
        recall(other["gid"], sym, f"replaced by {g}: {why}" if why else f"replaced by {g}", by)
        d = load()
        a = d["assign"][key(g, sym)]
    a.update(stage="deployed", deployed={"since": _now(), "by": by, "why": why})
    a.pop("user_off", None)
    save(d)
    game.append("gadget_deployed", gadget=g, symbol=sym, why=why, by=by)
    return a


def recall(g: str, sym: str, why: str = "", by: str = "fox") -> dict:
    """Switch an item OFF for a ticker (its open trade stays managed by the item watcher until it exits).
    Switched off by the user, it stays off for the Fox until the user switches it on again."""
    _guard_pin(g, sym, by, "recall")
    _guard_open(g, sym, by, "switched off")
    d = load()
    a = d["assign"].get(key(g, sym))
    if not a or a["stage"] != "deployed":
        raise ValueError(f"{g} is not deployed on {sym.upper()}")
    a.update(stage="live", recalled={"at": _now(), "by": by, "why": why})
    if by == "user":
        a["user_off"] = {"at": _now(), "why": why}
    save(d)
    game.append("gadget_recalled", gadget=g, symbol=sym.upper(), why=why, by=by)
    return a


def switch_item(g: str, on: bool, why: str = "", by: str = "user", replace: bool = False) -> dict:
    """The item's overall switch: turn it ON or OFF on every ticker it is crowned on.
    ON skips tickers where another item is ON (listed in "conflicts") unless replace=True, which switches those off.
    Returns {"changed": [SYM], "conflicts": [{symbol, gid, title}], "skipped": [{symbol, why}]}."""
    d = load()
    out = {"changed": [], "conflicts": [], "skipped": []}
    mine = sorted((a for a in d["assign"].values() if a["gid"] == g and a["stage"] in ("live", "deployed")),
                  key=lambda a: a["symbol"])
    if not mine:
        raise ValueError(f"{title(g, d)} is not crowned on any ticker")
    for a in mine:
        sym = a["symbol"]
        if (a["stage"] == "deployed") == on:
            continue
        try:
            if on:
                other = on_ticker(sym)
                if other and other["gid"] != g and not replace:
                    out["conflicts"].append({"symbol": sym, "gid": other["gid"], "title": title(other["gid"])})
                    continue
                deploy(g, sym, why, by, replace=replace)
            else:
                recall(g, sym, why, by)
            out["changed"].append(sym)
        except ValueError as e:
            out["skipped"].append({"symbol": sym, "why": str(e)})
    return out


# ---------------- crowning: a challenger takes over a ticker (no paper trial) ----------------

def crown_challenger(g: str, sym: str, why: str = "", by: str = "fox", force: bool = False) -> dict:
    """The Fox confirms a challenger: if its backtest evidence clears the bar against the ticker's champion NOW,
    it becomes the champion and is deployed (the previous champion item on that ticker is recalled).
    force=True (the user only): crown it even if it does not clear the bar, and PIN it (see pinned())."""
    sym = sym.upper()
    if force and by != "user":
        raise ValueError("only the user can crown an item that does not clear the evidence bar")
    d = load()
    rec = d["recipes"].get(g)
    if not rec:
        raise ValueError(f"unknown enchanted item {g}")
    old = champion(sym)
    if pinned(sym) and by != "user" and old["gid"] != g:
        raise ValueError(f"{sym}'s champion {old.get('title')} was crowned by the user (pinned): only the user may "
                         "replace it. Tell the user why you think it should change.")
    off = (d["assign"].get(key(g, sym)) or {}).get("user_off")
    if off and by != "user":
        raise ValueError(f"{title(g, d)} on {sym} was switched OFF by the user ({str(off.get('at', ''))[:10]}): only "
                         "the user may put it back to work. Tell the user why you think it should trade again.")
    res = duel(rec["recipe"], sym)
    if not res["beats"] and not force:
        raise ValueError(f"{title(g, d)} does not qualify on {sym}: {shortfall(res) or 'no result'}")
    cur = on_ticker(sym, d)                             # the item ON there now must finish its open trade first
    if cur and cur["gid"] != g:
        _guard_open(cur["gid"], sym, by, "replaced")
    if old["gid"] not in ("classic", g):
        oa = d["assign"].get(key(old["gid"], sym))
        if oa and oa["stage"] in ("deployed", "live"):     # kept as a former champion, re-tested every forge
            if oa["stage"] == "deployed":
                oa["recalled"] = {"at": _now(), "by": by, "why": f"replaced by {g}"}
            oa.update(stage="live", former_champion={"until": _now(), "replaced_by": g})
    a = d["assign"].get(key(g, sym)) or {"gid": g, "symbol": sym}
    a.update(stage="live", since=_now(), crowned={"at": _now(), "by": by, "why": why},
             backtest={"full": _slim(res["challenger"]["full"]), "oos": _slim(res["challenger"]["out_of_sample"]),
                       "baseline_score": res["champion"]["full"]["score"] if res["champion"] else None,
                       "beats": bool(res["beats"]), "ts": _now()})
    if force:
        a["crowned"]["by_user_over_bar"] = shortfall(res) or ""
    a.pop("paper", None)
    a.pop("former_champion", None)                      # a former champion can win the crown back
    d["assign"][key(g, sym)] = a
    d["recipes"][g]["graduated"] = _now()
    save(d)
    game.append("gadget_graduated", gadget=g, symbols=[sym], by=by, why=why, blueprint=rec.get("blueprint"))
    crown(sym, g, res, pin_why=(why or "crowned by the user") if by == "user" else None)
    if by == "user":
        a.pop("user_off", None)
        save(d)
    if by != "user" and target_why(sym) == "":            # crowned, but the Fox is not targeting the ticker: the
        cur = on_ticker(sym)                              # item waits in the arsenal (and the old one is put away)
        if cur and cur["gid"] != g:
            recall(cur["gid"], sym, f"replaced by {g} (kept OFF: not a target now)", by)
        return {**load()["assign"][key(g, sym)], "replaced": old["gid"],
                "note": f"crowned, kept OFF: {sym} is not a ticker you are targeting now"}
    return {**deploy(g, sym, why or "crowned champion", by, replace=True), "replaced": old["gid"]}


def formers(d: dict | None = None) -> list:
    """Former champions: replaced, kept in the ticker's inventory and re-tested against the champion each forge."""
    d = d or load()
    return [a for a in d["assign"].values() if a["stage"] == "live" and a.get("former_champion")]


def dethrone(sym: str, why: str, by: str = "rule") -> dict | None:
    """A champion that no longer meets the bar steps down: its item is recalled (kept as a former champion,
    re-tested every forge) and Fox Classic governs the ticker until a challenger qualifies."""
    sym = sym.upper()
    ch = champion(sym)
    if ch["gid"] == "classic":
        return None
    a_ = on_ticker(sym)
    if a_ and a_["gid"] == ch["gid"]:
        _guard_open(ch["gid"], sym, by, "dethroned")
    d = load()
    a = d["assign"].get(key(ch["gid"], sym))
    if a:
        if a["stage"] == "deployed":
            a["recalled"] = {"at": _now(), "by": by, "why": why}
        a.update(stage="live", former_champion={"until": _now(), "replaced_by": "classic", "why": why})
        save(d)
    c = champions()
    c.pop(sym, None)
    _save_champs(c)
    game.append("champion_dethroned", symbol=sym, gadget=ch["gid"], why=why, by=by)
    return {"symbol": sym, "gid": ch["gid"], "title": ch.get("title"), "why": why}


def recheck_champions(log=lambda m: None) -> list:
    """Every crowned item re-backtested on its ticker: one now holding an open trade deeper than the limit is
    dethroned (it cannot stop out under the Oath)."""
    out, st = [], backtest.settings()
    for sym, ch in list(champions().items()):
        if ch.get("gid") in (None, "classic") or ch.get("pinned"):   # the user's pick stays until the user changes it
            continue
        rec = load()["recipes"].get(ch["gid"], {}).get("recipe")
        if not rec:
            continue
        try:
            r = backtest.evaluate(rec, backtest.data_for(sym), st)
        except Exception as e:
            log(f"{sym}: re-check failed ({e})")
            continue
        loss = open_loss((r or {}).get("full"))
        if r and loss < -open_loss_limit():
            try:
                res = dethrone(sym, f"its backtest holds a trade open at {loss:+.1f}% (limit "
                                    f"-{open_loss_limit():g}%: under the Oath it would not stop out)")
            except ValueError as e:                   # its live trade is still open: it steps down after the exit
                log(f"{sym}: dethroning waits: {e}")
                continue
            if res:
                out.append(res)
                log(f"{sym}: {res['title']} dethroned: {res['why']}")
    return out


def challengers(d: dict | None = None) -> list:
    """Enchanted items waiting for the Fox's decision (bred, named, not yet crowned)."""
    d = d or load()
    return [a for a in d["assign"].values() if a["stage"] in ("candidate", "paper")]


# ---------------- proven items: crowned items, usable on other tickers where they fit ----------------
# (not to be confused with the Fox's skills, skills.py: layers of instructions on his prompt)

def proven(d: dict | None = None) -> dict:
    """{GID: recipe entry} for every crowned enchanted item (champion on at least one ticker)."""
    d = d or load()
    saved = {a["gid"] for a in d["assign"].values() if a["stage"] in ("live", "deployed")}
    return {g: d["recipes"][g] for g in saved if g in d["recipes"]}


def crafted(d: dict | None = None) -> dict:
    """{GID: recipe entry} for every item crafted from the user's design (workshop craft): reusable on any ticker
    where its backtest beats the champion, even before it was crowned anywhere."""
    d = d or load()
    return {g: r for g, r in d["recipes"].items() if r.get("crafted")}


def refresh_fits(log=lambda m: None) -> int:
    """Nightly: which tickers does each proven item (and each crafted item) fit now (the owl's cross-check)."""
    from dreadfox import workshop
    d = load()
    cache = {}
    for g, rec in {**crafted(d), **proven(d)}.items():
        home = sorted({a["symbol"] for a in d["assign"].values() if a["gid"] == g and a["stage"] in ("live", "deployed")})
        rec["fits"] = [f for f in workshop.cross_check(rec["recipe"], home[0] if home else "", cache=cache)
                       if f["symbol"] not in home]
        rec["fits_checked"] = _now()
    save(d)
    return len(proven(d))


def use_item(g: str, sym: str, why: str = "", by: str = "fox") -> dict:
    """Use a proven item on another ticker: allowed only if the backtest shows it fits there NOW (beats that
    ticker's champion on the same history, also out-of-sample, enough trades). Then it is deployed on it."""
    sym = sym.upper()
    p = pinned(sym)
    if p and by != "user" and champion(sym)["gid"] != g:
        raise ValueError(f"{sym}'s champion {champion(sym).get('title')} was crowned by the user (pinned): only the "
                         "user may replace it. Tell the user why you think it should change.")
    d = load()
    if g not in proven(d) and g not in crafted(d):
        raise ValueError(f"{g} is not proven yet (crown it on a ticker first)")
    a = d["assign"].get(key(g, sym))
    if a and a["stage"] in ("live", "deployed"):
        return deploy(g, sym, why, by, replace=True)
    _target_guard(sym, by)
    res = duel(d["recipes"][g]["recipe"], sym)
    if not res["beats"]:
        ch, cp = res.get("challenger") or {}, res.get("champion") or {}
        raise ValueError(f"{title(g, d)} does not fit {sym}: score {ch.get('full', {}).get('score')} vs its champion "
                         f"{cp.get('full', {}).get('score')} (needs to beat it, also out-of-sample)")
    d["assign"][key(g, sym)] = {"gid": g, "symbol": sym, "stage": "live", "since": _now(), "via": "proven item fit",
                                "backtest": {"full": _slim(res["challenger"]["full"]),
                                             "oos": _slim(res["challenger"]["out_of_sample"]),
                                             "baseline_score": res["champion"]["full"]["score"],
                                             "beats": True, "ts": _now()}}
    save(d)
    game.append("item_reused", gadget=g, symbol=sym, why=why, by=by)
    crown(sym, g, res)
    return deploy(g, sym, why or "the proven item fits this ticker", by, replace=True)


def deployed() -> list:
    return [a for a in load()["assign"].values() if a["stage"] == "deployed"]


# ---------------- current backtest of every item on every ticker it is crowned on ----------------

def retest_all(force: bool = False, max_age_min: float = 30, log=lambda m: None) -> dict:
    """Backtest every crowned item again on each of its tickers, on the latest bars, against what would trade that
    ticker otherwise: the item ON there (if it is another one), else Fox Classic, on the SAME stretch of history.
    Raw scores are not comparable between items (bar size and history length differ), so the edge is what counts.
    Kept in state/warden/retest.json; recomputed when older than max_age_min (or force). Returns {"ts", "rows"}."""
    try:
        cur = json.loads(RETEST.read_text())
    except (OSError, ValueError):
        cur = {}
    if not force and cur.get("ts"):
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(cur["ts"])).total_seconds() / 60
        if age < max_age_min:
            return cur
    d = load()
    st = backtest.settings()
    on = {a["symbol"]: a["gid"] for a in d["assign"].values() if a["stage"] == "deployed"}
    data_c, rows = {}, {}
    for a in d["assign"].values():
        if a["stage"] not in ("live", "deployed"):
            continue
        g, sym = a["gid"], a["symbol"]
        rec = d["recipes"].get(g, {}).get("recipe")
        if not rec:
            continue
        try:
            if sym not in data_c:
                data_c[sym] = backtest.data_for(sym)
            me = backtest.evaluate(rec, data_c[sym], st)
            if not me:
                rows[key(g, sym)] = {"error": "not enough price history at its bar size"}
                continue
            alt_g = on.get(sym) if on.get(sym) not in (None, g) else "classic"
            alt_rec = (d["recipes"].get(alt_g, {}).get("recipe") if alt_g != "classic" else None) or backtest.fox_classic()
            alt = backtest.evaluate(alt_rec, data_c[sym], st, since=me["full"]["from"], min_bars=3)
        except Exception as e:
            log(f"{g} {sym}: re-test failed ({e})")
            rows[key(g, sym)] = {"error": f"{type(e).__name__}: {e}"}
            continue
        f, o = me["full"], me["out_of_sample"]
        af, ao = (alt or {}).get("full") or {}, (alt or {}).get("out_of_sample") or {}
        edge = round(f["score"] - af["score"], 2) if af else None
        vs_t = "Fox Classic" if alt_g == "classic" else title(alt_g, d)
        miss = (shortfall({"challenger": me, "champion": alt}, rec.get("tf")).replace("vs champion", f"vs {vs_t}")
                .replace("than the champion", f"than {vs_t}") if alt else "no comparison possible on this history")
        rows[key(g, sym)] = {
            "score": f["score"], "oos": o["score"], "trades": f["trades"], "oos_trades": o["trades"],
            "win": f.get("win_rate"), "ret": f.get("total_return_pct"), "bh": f.get("buy_hold_pct"),
            "dd": f.get("max_drawdown_pct"), "from": str(f.get("from", ""))[:10], "to": str(f.get("to", ""))[:10],
            "open_loss": open_loss(f), "vs": alt_g, "vs_title": "Fox Classic" if alt_g == "classic" else title(alt_g, d),
            "vs_score": af.get("score"), "vs_oos": ao.get("score"), "edge": edge, "beats": not miss, "missing": miss}
    out = {"ts": _now(), "rows": rows}
    RETEST.parent.mkdir(parents=True, exist_ok=True)
    tmp = RETEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1))
    tmp.replace(RETEST)
    log(f"re-tested {len(rows)} item/ticker pairs")
    return out


def retest_line(r: dict | None) -> str:
    """One line for a ticker's current backtest (CLI and the Fox's notes)."""
    if not r:
        return "not re-tested yet"
    if r.get("error"):
        return f"re-test: {r['error']}"
    v = "BEATS" if r["beats"] else "does not beat"
    return (f"now {v} {r['vs_title']}{'' if r['beats'] else ' (' + r.get('missing', '') + ')'}: edge {r['edge']:+g} (score {r['score']} vs {r['vs_score']}), out-of-sample "
            f"{r['oos']} vs {r['vs_oos']}, {r['trades']} trades, win {r['win']}%, return {r['ret']}% vs buy & hold "
            f"{r['bh']}%, max drawdown {r['dd']}% ({r['from']} to {r['to']})")


def catalog(d: dict | None = None, open_trades: list | None = None) -> list:
    """The Enchanted Items list: every item the Fox has forged and crowned (plus items crafted from the user's
    designs), one entry per item with each ticker it is crowned on and whether it is ON there (deployed: the item
    watcher trades it) or OFF (in the arsenal). Waiting challengers and retired items are not in it.
    [{gid, title, kind, lore, tf, by, created, crafted, on, tickers: [{symbol, on, champion, pinned, user_off,
      since, by, why, score, baseline, oos, open_trade}]}], ON items first."""
    d = d or load()
    champs = champions()
    ot = {(t["gid"], t["symbol"]): t for t in (open_trades or [])}
    try:
        now = json.loads(RETEST.read_text())
    except (OSError, ValueError):
        now = {}
    rt = now.get("rows", {})
    try:
        from dreadfox import raid
        tg = raid.targets()
    except Exception:
        tg = None
    out = {}
    for a in d["assign"].values():
        if a["stage"] not in ("live", "deployed"):
            continue
        g, sym = a["gid"], a["symbol"]
        rec = d["recipes"].get(g)
        if not rec:
            continue
        it = out.setdefault(g, _catalog_item(g, rec))
        bt = a.get("backtest") or {}
        ev = a.get("deployed") if a["stage"] == "deployed" else (a.get("recalled") or a.get("crowned") or {})
        ch = champs.get(sym) or {}
        t = ot.get((g, sym))
        it["tickers"].append({
            "symbol": sym, "on": a["stage"] == "deployed", "champion": ch.get("gid") == g,
            "pinned": bool(ch.get("gid") == g and ch.get("pinned")), "user_off": a.get("user_off"),
            "former": bool(a.get("former_champion")), "since": str((ev or {}).get("since") or (ev or {}).get("at") or a.get("since", ""))[:16],
            "by": (ev or {}).get("by", ""), "why": (ev or {}).get("why", ""),
            "score": (bt.get("full") or {}).get("score"), "baseline": bt.get("baseline_score"),
            "oos": (bt.get("oos") or {}).get("score"), "trades": (bt.get("full") or {}).get("trades"),
            "open_trade": {k: t.get(k) for k in ("qty", "entry", "opened")} if t else None,
            "now": rt.get(key(g, sym)), "now_ts": now.get("ts"),
            "target": None if tg is None else sym in tg["tickers"],
            "target_why": (tg or {}).get("tickers", {}).get(sym, "")})
    for g, rec in d["recipes"].items():                 # crafted from the user's design, not crowned anywhere yet
        if rec.get("crafted") and g not in out:
            out[g] = _catalog_item(g, rec)
    for it in out.values():
        it["tickers"].sort(key=lambda x: (not x["on"], not x["champion"], x["symbol"]))
        it["on"] = sum(1 for x in it["tickers"] if x["on"])
        syms = [x["symbol"] for x in it["tickers"]]               # the ticker its report opens on first: where it was bred
        it["home"] = it["origin"].get("symbol") if it["origin"].get("symbol") in syms else (syms[0] if syms else "")
    return sorted(out.values(), key=lambda it: (not it["on"], it["title"].lower()))


def _origin(rec: dict) -> dict:
    """Where an item came from: the owl's blueprint (its hunt day and ticker), a lab run, or the user's design."""
    bid = rec.get("blueprint") or ""
    o = {"blueprint": bid, "by": rec.get("forged_by") or rec.get("by", ""), "created": str(rec.get("created", ""))[:10]}
    if bid.startswith("B-"):                               # B-YYYY-MM-DD-SYM: readable even after the blueprint is pruned
        parts = bid.split("-")
        chat = len(parts) > 5 and parts[-1][:1] == "W" and parts[-1][1:].isdigit()   # B-...-SYM-Wn: from a chat
        o.update(day="-".join(parts[1:4]), symbol="-".join(parts[4:-1] if chat or (len(parts) > 5 and parts[-1].isdigit())
                                                         else parts[4:]))
        o["text"] = (f"from the Warden's chat with you on {o['day']} ({o['symbol']}, blueprint {bid})" if chat else
                     f"from the owl's {o['symbol']} hunt of {o['day']} (blueprint {bid})") + f", forged by the {o['by'] or 'Fox'}"
    elif rec.get("crafted"):
        o["text"] = f"crafted from your design by the {rec['crafted'].get('by', 'fox')} on {o['created']}"
    else:
        o["text"] = f"made by the {o['by'] or 'Fox'} on {o['created']}" + (f" (lab run {bid})" if bid else "")
    return o


def _catalog_item(g: str, rec: dict) -> dict:
    r = rec.get("recipe", {})
    return {"gid": g, "title": r.get("title") or r.get("name") or g, "kind": r.get("kind"), "lore": r.get("lore", ""),
            "origin": _origin(rec),
            "tf": r.get("tf", "1d"), "by": rec.get("forged_by") or rec.get("by", ""), "created": str(rec.get("created", ""))[:10],
            "crafted": bool(rec.get("crafted")), "fits": [f["symbol"] for f in rec.get("fits", [])][:8], "tickers": []}


def catalog_md(d: dict | None = None) -> str:
    """The Enchanted Items list as text (CLI `items catalog`)."""
    from dreadfox import gadget_exec
    retest_all()
    rows = catalog(d, gadget_exec.open_trades())
    if not rows:
        return "no enchanted items yet (the Fox forges them from the Warden's blueprints)"
    out = []
    for it in rows:
        out.append(f"{it['gid']} {it['title']} [{it['tf']}]" + (" (crafted from the user's design)" if it["crafted"] else ""))
        for t in it["tickers"]:
            flags = [x for x, on in (("champion", t["champion"]), ("pinned by the user", t["pinned"]),
                                     ("switched off by the user", bool(t["user_off"]) and not t["on"]),
                                     ("former champion", t["former"])) if on]
            tr = t["open_trade"]
            out.append(f"   {'ON ' if t['on'] else 'off'} {t['symbol']:6} {retest_line(t['now'])}"
                       + (f" · {', '.join(flags)}" if flags else "")
                       + (f" · open trade {tr['qty']:g} @ {tr['entry']:.2f}" if tr else ""))
        if not it["tickers"]:
            out.append("   not crowned on any ticker yet" + (f" · fits {', '.join(it['fits'])}" if it["fits"] else ""))
    return "\n".join(out)


# ---------------- the Warden's notes, for the Fox ----------------

def notes_md(max_lines: int = 45) -> str:
    try:
        n = json.loads(NOTES.read_text())
    except (OSError, ValueError):
        n = {}
    d = load()
    out = []
    held = {p["symbol"] for p in (game.sync()["sheet"].get("account") or {}).get("positions", [])}
    if n:
        out.append(f"_The Warden's research for {n.get('for_day', n.get('date', '?'))}: supporting advice only. You "
                   "decide; weigh it against your own memories and results, and question it._")
        if n.get("summary"):
            out.append(f"- **Summary:** {n['summary']}")
    champs = champions()
    dep = {a["symbol"]: a for a in d["assign"].values() if a["stage"] == "deployed"}
    live = [a for a in d["assign"].values() if a["stage"] == "live"]
    if champs:
        out.append("- **Champions** (best strategy so far per ticker; everywhere else Fox Classic, your own rules): " + "; ".join(
            f"{s} → {v['gid']} {v.get('title', '')}{' [deployed]' if s in dep else ' [NOT deployed]'}"
            for s, v in sorted(champs.items())))
    sk = {**crafted(d), **proven(d)}
    if sk:
        out.append("- **Proven items** (crowned items, incl. ones crafted from the user's designs; use one on another ticker with "
                   "`items use GID SYM`, only where it fits): "
                   + "; ".join(f"{g} {title(g, d)} fits {', '.join(f['symbol'] for f in rec.get('fits', [])[:6]) or 'no other ticker yet'}"
                               for g, rec in sk.items()))
    if live:
        out.append("- **Arsenal** (crowned, switched OFF now; ⛔ = switched off by the user: only the user switches it "
                   "back on): " + "; ".join(
            f"{a['gid']} {title(a['gid'], d)} on {a['symbol']}{' ⛔' if a.get('user_off') else ''}" for a in live))
    if dep:
        out.append("- **Deployed** (the item watcher trades these): " + "; ".join(
            f"{a['gid']} {title(a['gid'], d)} on {s}" for s, a in sorted(dep.items())))
    try:
        rt = retest_all().get("rows", {})
    except Exception:
        rt = {}
    weak = [f"{a['gid']} {title(a['gid'], d)} on {a['symbol']} (edge {rt[k]['edge']:+g} vs {rt[k]['vs_title']})"
            for k, a in d["assign"].items() if a["stage"] == "deployed" and (rt.get(k) or {}).get("edge") is not None
            and not rt[k]["beats"]]
    strong = [f"{a['gid']} {title(a['gid'], d)} on {a['symbol']} (edge {rt[k]['edge']:+g} vs {rt[k]['vs_title']})"
              for k, a in d["assign"].items() if a["stage"] == "live" and not a.get("user_off")
              and (rt.get(k) or {}).get("beats")]
    if weak:
        out.append("- **ON items whose current backtest no longer beats the alternative** (consider switching OFF; "
                   "details: `items catalog`): " + "; ".join(weak))
    if strong:
        out.append("- **OFF items whose current backtest beats what trades the ticker now** (consider switching ON "
                   "with `items deploy GID SYM \"why\" --replace`): " + "; ".join(strong))
    waiting = challengers(d)
    if waiting:
        out.append("- **Challengers waiting for your decision** (crown in your forge if they still qualify): " + "; ".join(
            f"{a['gid']} {title(a['gid'], d)} on {a['symbol']}" for a in waiting))
    tick = (n.get("tickers") or {}) if n else {}
    try:                                                # strongest first after your holdings
        from dreadfox import workshop as _w
        strength = {b["symbol"]: (bool(b.get("beats")) and (b.get("trades") or 0) >= 5 and bool(b.get("oos_trades")),
                                  b.get("score") or 0) for b in _w.blueprints() if b["day"] == n.get("for_day")}
    except Exception:
        strength = {}
    order = sorted(tick, key=lambda x: (x not in held, not strength.get(x, (False, 0))[0], -strength.get(x, (False, 0))[1]))
    if tick:
        out.append(f"- The owl's line-up has {len(tick)} strategies (your holdings first, then the strongest). These "
                   "lines are his summary only: run `$PY -m dreadfox.workshop blueprints` for every one with its full "
                   "indicator set, exits and evidence, and `workshop blueprint B-...` for one in full.")
    for sym in order:
        out.append(f"- **{sym}**{' (held)' if sym in held else ''}: {tick[sym]}")
    if not out:
        return "_The Warden has not published a hunt yet._"
    if len(out) > max_lines:
        out = out[:max_lines] + [f"- … {len(out) - max_lines} more: see `$PY -m dreadfox.workshop blueprints`"]
    return _fit_notes(out)


# The Fox's prompt goes to claude on stdin now, but it must stay lean: on 2026-12-03 these notes grew to ~49 KB and
# pushed the whole loop prompt past Linux's 128 KB per-argument cap, so every run failed (exit 126) for a day.
NOTES_LINE_CAP = 1500                                  # chars per line; the full lists are one command away
NOTES_BUDGET = 20000                                   # chars for the whole section
_FULL_AT = {"**Champions**": "items champions", "**Proven items**": "items proven", "**Arsenal**": "items list live",
            "**Deployed**": "items list deployed", "**ON items": "items catalog", "**OFF items": "items catalog"}


def _fit_notes(lines: list, cap: int = NOTES_LINE_CAP, budget: int = NOTES_BUDGET) -> str:
    out, used = [], 0
    for i, ln in enumerate(lines):
        if len(ln) > cap:
            cmd = next((c for k, c in _FULL_AT.items() if k in ln[:40]), "workshop blueprints")
            cut = ln.rfind("; ", 0, cap)
            ln = ln[:cut if cut > cap // 2 else cap] + f"; … (cut for length: the full list is `$PY -m dreadfox.{cmd}`)"
        if used + len(ln) > budget:
            out.append(f"- … {len(lines) - i} more lines cut for length: see `$PY -m dreadfox.workshop blueprints` "
                       "and `$PY -m dreadfox.items catalog`")
            break
        out.append(ln)
        used += len(ln) + 1
    return "\n".join(out)


def main(argv):
    cmd = argv[0] if argv else ""
    try:
        if cmd == "list":
            d = load()
            for a in sorted(d["assign"].values(), key=lambda a: (STAGES.index(a["stage"]), a["symbol"])):
                if len(argv) > 1 and a["stage"] != argv[1]:
                    continue
                bt = a.get("backtest", {})
                print(f"{a['stage']:9} {a['gid']} {a['symbol']:6} {title(a['gid'], d)[:34]:34} score "
                      f"{bt.get('full', {}).get('score')} (champion {bt.get('baseline_score')}) "
                      f"oos {bt.get('oos', {}).get('score')}"
                      + (f" | paper {a['paper'].get('trades', 0)}t {a['paper'].get('net_pct', 0)}%" if a.get("paper") else ""))
        elif cmd == "show" and len(argv) > 1:
            d = load()
            r = d["recipes"][argv[1]]
            print(json.dumps({**r, "rules": recipes.describe(r["recipe"]),
                              "assignments": [a for a in d["assign"].values() if a["gid"] == argv[1]]}, indent=1))
        elif cmd == "proven":
            d = load()
            sk = {**crafted(d), **proven(d)}
            for g, rec in sk.items():
                on = sorted(a["symbol"] + ("*" if a["stage"] == "deployed" else "") for a in d["assign"].values()
                            if a["gid"] == g and a["stage"] in ("live", "deployed"))
                fits = ", ".join(f"{f['symbol']} ({f['score']} vs {f['champion_score']})" for f in rec.get("fits", [])[:8])
                print(f"{g} {title(g, d)} [{rec['recipe'].get('tf', '1d')}] · "
                      + (f"saved on {', '.join(on)} (* deployed)" if on else "crafted from the user's design, not crowned yet")
                      + f" · fits: {fits or 'no ticker yet'}")
            if not sk:
                print("no proven items yet (an enchanted item is proven once the Fox crowns it on a ticker)")
        elif cmd == "crown" and len(argv) > 2:
            print(json.dumps(crown_challenger(argv[1], argv[2], " ".join(argv[3:])), indent=1))
        elif cmd == "use" and len(argv) > 2:
            print(json.dumps(use_item(argv[1], argv[2], " ".join(argv[3:])), indent=1))
        elif cmd == "champions":
            print(json.dumps(champions(), indent=1))
        elif cmd == "catalog":
            print(catalog_md())
        elif cmd == "targets":
            print(targets_md())
        elif cmd == "retest":
            r = retest_all(force=True)
            print(f"re-tested {len(r['rows'])} item/ticker pairs at {r['ts']}; see `items catalog`")
        elif cmd in ("deploy", "on") and len(argv) > 2:
            rep = "--replace" in argv
            rest = [x for x in argv[3:] if x != "--replace"]
            print(json.dumps(deploy(argv[1], argv[2], " ".join(rest), replace=rep), indent=1))
        elif cmd in ("recall", "off", "retire", "scrap") and len(argv) > 2:
            fn = {"recall": recall, "off": recall, "retire": retire, "scrap": retire}[cmd]
            print(json.dumps(fn(argv[1], argv[2], " ".join(argv[3:])), indent=1))
        elif cmd == "notes-md":
            print(notes_md())
        else:
            print(__doc__)
            return 2
    except (ValueError, KeyError) as e:
        print(f"error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
