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
  .venv/bin/python -m dreadfox.gadgets deploy GID SYM "why"     (the Fox: a live gadget goes to work)
  .venv/bin/python -m dreadfox.gadgets skills                    saved skills and the other tickers they fit
  .venv/bin/python -m dreadfox.gadgets use GID SYM "why"         use a saved skill on another ticker (must fit)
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
    return {"pct_of_hp": float(lv.get("pct_of_hp", 5)), "max_open": int(lv.get("max_open", 3))}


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


def evidence_bar() -> tuple:
    """(beat_by, min_trades, min_oos_trades): what a strategy needs to take over a ticker (no paper trial)."""
    c = game.cfg().get("warden", {}).get("study", {})
    return float(c.get("beat_by", 5.0)), int(c.get("min_trades", 10)), int(c.get("min_oos_trades", 3))


def open_loss_limit() -> float:
    """A strategy whose trade is still open this far under water at the end of its backtest cannot be crowned
    (warden.study.max_open_loss_pct): under the Oath it would hold that loss instead of stopping out."""
    return float(game.cfg().get("warden", {}).get("study", {}).get("max_open_loss_pct", 10.0))


def open_loss(m: dict) -> float:
    return float(((m or {}).get("open") or {}).get("unrealized_pct", 0.0) or 0.0)


def shortfall(res: dict) -> str:
    """Why a duel result does not qualify (empty if it does)."""
    beat_by, mt, mo = evidence_bar()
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


def duel(challenger: dict, sym: str, data: dict | None = None, st: dict | None = None,
         champ_cache: dict | None = None) -> dict:
    """Challenger vs the ticker's champion on the SAME stretch of history (the challenger's window).
    champ_cache: reuse the champion's result for (ticker, window) across many challengers."""
    data = data or backtest.data_for(sym)
    st = st or backtest.settings()
    ch = backtest.evaluate(challenger, data, st)
    if not ch:
        return {"challenger": None, "champion": None, "beats": False}
    since = ch["full"]["from"]
    ck = (sym, str(since)[:10])
    if champ_cache is not None and ck in champ_cache:
        champ = champ_cache[ck]
    else:
        champ = backtest.evaluate(champion_recipe(sym), data, st, since=since, min_bars=3)
        if champ_cache is not None:
            champ_cache[ck] = champ
    if not champ:                                     # no fair comparison possible: no crown
        return {"challenger": ch, "champion": None, "beats": False, "since": since, "margin": None}
    beat_by, min_trades, min_oos = evidence_bar()
    b_full = champ["full"]["score"] if champ else 0.0
    b_oos = champ["out_of_sample"]["score"] if champ else 0.0
    beats = (open_loss(ch["full"]) >= -open_loss_limit()
             and ch["full"]["trades"] >= min_trades and ch["out_of_sample"]["trades"] >= min_oos
             and ch["full"]["score"] > 0 and ch["out_of_sample"]["score"] > 0
             and ch["full"]["score"] - b_full >= beat_by and ch["out_of_sample"]["score"] > b_oos)
    return {"challenger": ch, "champion": champ, "beats": beats, "since": since,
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


def deploy(g: str, sym: str, why: str = "", by: str = "fox") -> dict:
    d = load()
    a = d["assign"].get(key(g, sym))
    if not a or a["stage"] not in ("live", "deployed"):
        raise ValueError(f"{g} on {sym.upper()} is not crowned there (crown it first: workshop crown {g} {sym.upper()})")
    a.update(stage="deployed", deployed={"since": _now(), "by": by, "why": why})
    save(d)
    game.append("gadget_deployed", gadget=g, symbol=sym.upper(), why=why, by=by)
    return a


def recall(g: str, sym: str, why: str = "", by: str = "fox") -> dict:
    _guard_pin(g, sym, by, "recall")
    d = load()
    a = d["assign"].get(key(g, sym))
    if not a or a["stage"] != "deployed":
        raise ValueError(f"{g} is not deployed on {sym.upper()}")
    a.update(stage="live", recalled={"at": _now(), "by": by, "why": why})
    save(d)
    game.append("gadget_recalled", gadget=g, symbol=sym.upper(), why=why, by=by)
    return a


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
    res = duel(rec["recipe"], sym)
    if not res["beats"] and not force:
        raise ValueError(f"{title(g, d)} does not qualify on {sym}: {shortfall(res) or 'no result'}")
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
    return {**deploy(g, sym, why or "crowned champion", by), "replaced": old["gid"]}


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
            res = dethrone(sym, f"its backtest holds a trade open at {loss:+.1f}% (limit -{open_loss_limit():g}%: "
                                "under the Oath it would not stop out)")
            if res:
                out.append(res)
                log(f"{sym}: {res['title']} dethroned: {res['why']}")
    return out


def challengers(d: dict | None = None) -> list:
    """Enchanted items waiting for the Fox's decision (bred, named, not yet crowned)."""
    d = d or load()
    return [a for a in d["assign"].values() if a["stage"] in ("candidate", "paper")]


# ---------------- skills: saved items, usable on other tickers where they fit ----------------

def skills(d: dict | None = None) -> dict:
    """{GID: recipe entry} for every crowned enchanted item (champion on at least one ticker)."""
    d = d or load()
    saved = {a["gid"] for a in d["assign"].values() if a["stage"] in ("live", "deployed")}
    return {g: d["recipes"][g] for g in saved if g in d["recipes"]}


def refresh_skill_fits(log=lambda m: None) -> int:
    """Nightly: which tickers does each saved skill fit now (the owl's cross-check)."""
    from dreadfox import workshop
    d = load()
    cache = {}
    for g, rec in skills(d).items():
        home = sorted({a["symbol"] for a in d["assign"].values() if a["gid"] == g and a["stage"] in ("live", "deployed")})
        rec["fits"] = [f for f in workshop.cross_check(rec["recipe"], home[0] if home else "", cache=cache)
                       if f["symbol"] not in home]
        rec["fits_checked"] = _now()
    save(d)
    return len(skills(d))


def use_skill(g: str, sym: str, why: str = "", by: str = "fox") -> dict:
    """Use a saved skill on another ticker: allowed only if the backtest shows it fits there NOW (beats that
    ticker's champion on the same history, also out-of-sample, enough trades). Then it is deployed on it."""
    sym = sym.upper()
    d = load()
    if g not in skills(d):
        raise ValueError(f"{g} is not a skill yet (crown it on a ticker first)")
    a = d["assign"].get(key(g, sym))
    if a and a["stage"] in ("live", "deployed"):
        return deploy(g, sym, why, by)
    res = duel(d["recipes"][g]["recipe"], sym)
    if not res["beats"]:
        ch, cp = res.get("challenger") or {}, res.get("champion") or {}
        raise ValueError(f"{title(g, d)} does not fit {sym}: score {ch.get('full', {}).get('score')} vs its champion "
                         f"{cp.get('full', {}).get('score')} (needs to beat it, also out-of-sample)")
    d["assign"][key(g, sym)] = {"gid": g, "symbol": sym, "stage": "live", "since": _now(), "via": "skill fit",
                                "backtest": {"full": _slim(res["challenger"]["full"]),
                                             "oos": _slim(res["challenger"]["out_of_sample"]),
                                             "baseline_score": res["champion"]["full"]["score"],
                                             "beats": True, "ts": _now()}}
    save(d)
    game.append("skill_applied", gadget=g, symbol=sym, why=why, by=by)
    crown(sym, g, res)
    return deploy(g, sym, why or "skill fits this ticker", by)


def deployed() -> list:
    return [a for a in load()["assign"].values() if a["stage"] == "deployed"]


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
    sk = skills(d)
    if sk:
        out.append("- **Skills** (saved items; use one on another ticker with `items use GID SYM`, only where it fits): "
                   + "; ".join(f"{g} {title(g, d)} fits {', '.join(f['symbol'] for f in rec.get('fits', [])[:6]) or 'no other ticker yet'}"
                               for g, rec in sk.items()))
    if live:
        out.append("- **Arsenal** (crowned, not deployed now): " + "; ".join(
            f"{a['gid']} {title(a['gid'], d)} on {a['symbol']}" for a in live))
    if dep:
        out.append("- **Deployed** (the item watcher trades these): " + "; ".join(
            f"{a['gid']} {title(a['gid'], d)} on {s}" for s, a in sorted(dep.items())))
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
        elif cmd == "skills":
            d = load()
            sk = skills(d)
            for g, rec in sk.items():
                on = sorted(a["symbol"] + ("*" if a["stage"] == "deployed" else "") for a in d["assign"].values()
                            if a["gid"] == g and a["stage"] in ("live", "deployed"))
                fits = ", ".join(f"{f['symbol']} ({f['score']} vs {f['champion_score']})" for f in rec.get("fits", [])[:8])
                print(f"{g} {title(g, d)} [{rec['recipe'].get('tf', '1d')}] · saved on {', '.join(on)} (* deployed)"
                      f" · also fits: {fits or 'no other ticker yet'}")
            if not sk:
                print("no skills yet (an enchanted item becomes a skill once the Fox crowns it on a ticker)")
        elif cmd == "crown" and len(argv) > 2:
            print(json.dumps(crown_challenger(argv[1], argv[2], " ".join(argv[3:])), indent=1))
        elif cmd == "use" and len(argv) > 2:
            print(json.dumps(use_skill(argv[1], argv[2], " ".join(argv[3:])), indent=1))
        elif cmd == "champions":
            print(json.dumps(champions(), indent=1))
        elif cmd in ("deploy", "recall", "retire", "scrap") and len(argv) > 2:
            fn = {"deploy": deploy, "recall": recall, "retire": retire, "scrap": retire}[cmd]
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
