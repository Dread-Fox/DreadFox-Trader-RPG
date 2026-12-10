"""The workshop: the strategy tool used by the Warden (at night, to research) and by the Fox (in his forge).

The owl (DREADFOX_WORKSHOP_SOURCE=owl, his only tool):
  workshop briefing | families | chart SYM
  workshop evolve SYM fam1,fam2[,fam3] [--tf ..] [--filter ..[,..]] [--style uptrend_swing|multi_tf]
                                    up to 3 tries per ticker per night; the best try is kept. multi_tf: 2-3
                                    timeframes, each with its own rules, buying when they agree (all or 2 of 3);
                                    fam@tf pins families to timeframes (ma@1d,macd@1h,rsi@30m)
  workshop submit SYM "<Name>" "<explanation for the Fox>"
                                    name tonight's best try as an ENCHANTED ITEM (its kind follows the ticker:
                                    `workshop identity SYM`) and hand it to the Fox as a BLUEPRINT (counts toward
                                    the quota). The Fox decides which to crown (no paper trial): a strategy takes
                                    over a ticker only if its backtest evidence clears the bar.
The Fox (DREADFOX_WORKSHOP_SOURCE=fox, in his forge session):
  workshop blueprints [SYM]         the owl's blueprints: name and kind, evidence (trades, return, drawdown, vs the
                                    champion), the full indicator set and exits, and the owl's explanation
  workshop blueprint B-...          one blueprint in full: evidence by period, its last trades, the exact recipe JSON
  workshop evolve SYM fams [--tf ..] [--filter ..] [--style ..]   breed his own (a lab run L-...)
  workshop tune SYM                 tune Fox Classic (his own rules) for this ticker (a lab run L-...)
  workshop test SYM '<recipe json>' backtest an edited recipe against the champion (a lab run L-...)
  workshop crown <B-...|G-...> SYM "<why>"   make the owl's strategy (keeps his name) the ticker's champion and
                                    deploy it, if its backtest evidence clears the bar (no paper trial)
  workshop crown <L-...> SYM "<Name>" "<why>"   the same for his own lab run, named by him
  workshop crown-qualifying         the rule (run at the start of every forge): on every ticker the best challenger
                                    that clears the bar (blueprints, waiting items, former champions) is crowned
The Warden in chat with the user (DREADFOX_WORKSHOP_SOURCE=warden): briefing, families, chart, identity, evolve and
test run in the lab (L-..., no quota, tonight's hunt untouched), blueprints / blueprint to read, and
  workshop propose L-... "<Name>" "<explanation>"   hand a lab run to the Fox as a blueprint (only when the user
                                    agrees); it joins the current hunt's line-up, so the Fox's forge meets it
Champions: each ticker's best strategy so far. Fox Classic (his own rules) until a gadget beats it.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

from dreadfox import backtest, evolve, gadgets, game, kinds, recipes, ta

DIR = game.STATE / "warden" / "hunts"
CURRENT = game.STATE / "warden" / "hunt_current.json"
EVENTS = game.STATE / "warden" / "events.jsonl"
LAB = game.STATE / "warden" / "lab"
BLUEPRINTS = game.STATE / "warden" / "blueprints.json"
MAX_TRIES = 3


def source() -> str:
    """Who is using the workshop: the owl (his session), auto (the code), or user (the app's lab)."""
    return os.environ.get("DREADFOX_WORKSHOP_SOURCE", "owl")


def log_event(cmd: str, sym: str = "", text: str = "", **kw):
    """The hunt's live log, shown on the app's Workshop page."""
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": _now(), "day": current().get("day"), "by": kw.pop("by", None) or source(), "cmd": cmd,
           "symbol": sym.upper(), "text": text[:400], **kw}
    with EVENTS.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def events(n: int = 300) -> list:
    try:
        lines = EVENTS.read_text().splitlines()[-n:]
    except OSError:
        return []
    out = []
    for l in lines:
        try:
            out.append(json.loads(l))
        except ValueError:
            pass
    return out


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def current() -> dict:
    try:
        return json.loads(CURRENT.read_text())
    except (OSError, ValueError):
        return {"day": datetime.now().date().isoformat(), "tickers": []}


def hunt_file(day: str, sym: str):
    return DIR / day / f"{sym.upper()}.json"


def hunt(day: str, sym: str) -> dict:
    try:
        return json.loads(hunt_file(day, sym).read_text())
    except (OSError, ValueError):
        return {"symbol": sym.upper(), "day": day, "tries": [], "best": None, "named": None}


def _save_hunt(h: dict):
    p = hunt_file(h["day"], h["symbol"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(h, indent=1))


def delivered(day: str) -> set:
    d = DIR / day
    out = set()
    for f in d.glob("*.json") if d.exists() else []:
        try:
            if json.loads(f.read_text()).get("named"):
                out.add(f.stem)
        except (OSError, ValueError):
            pass
    return out


def history(sym: str | None = None, limit: int = 200) -> list:
    """Named winners of earlier nights (newest first), optionally for one ticker."""
    out = []
    for day_dir in sorted(DIR.glob("*"), reverse=True) if DIR.exists() else []:
        for f in day_dir.glob("*.json"):
            if sym and f.stem != sym.upper():
                continue
            try:
                h = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if h.get("named") and h.get("best"):
                out.append({**h["best"], "day": h["day"], "symbol": h["symbol"], **h["named"]})
        if len(out) >= limit:
            break
    return out


def min_days() -> dict:
    d = game.cfg().get("warden", {}).get("study", {}).get("min_history_days", {})
    return {"1m": 3, "5m": 5, "10m": 5, "30m": 20, "1h": 40, "1d": 250, **d}   # short bars need few days: the
    # trade-count bar (gadgets.evidence_bar) still demands enough trades, in and out of sample


def usable_tfs(data: dict) -> list:
    md = min_days()
    from dreadfox import bars as _bars
    return [tf for tf in recipes.TFS
            if max(_bars.sessions(data.get(tf) or []), _bars.sessions(data.get(f"24h:{tf}") or [])) >= md[tf]]


# ---------------- commands ----------------

def plan_setup(fams: list, tf: str, filters: list | None, style: str, ok: list) -> tuple:
    """fam@tf pairs and the multi_tf style, before breeding: (families, tf, filters, style). The trading timeframe is
    the finest named; with multi_tf and no coarser timeframes given, up to two usable ones are added (a middle one
    and the daily)."""
    fams, tf, filters, plan = evolve.parse_plan(fams, tf, filters)
    if plan:
        bad = [t for t in {tf, *filters} if t not in ok]
        if bad:
            raise ValueError(f"too little history yet on {', '.join(sorted(bad))} (usable: {', '.join(ok) or 'none'})")
        return [f"{f}@{t}" for f, t in plan], tf, filters, "multi_tf"
    filters = [f for f in (filters or []) if f in ok]
    if style == "multi_tf" and not filters:
        coarser = [t for t in ok if recipes.TFS.index(t) > recipes.TFS.index(tf)]
        mid = [t for t in coarser if t != "1d"]
        filters = ([mid[len(mid) // 2]] if mid else []) + (["1d"] if "1d" in coarser else [])
        if not filters:
            raise ValueError(f"multi_tf: no coarser timeframe with enough history than {tf} (usable: {', '.join(ok)})")
    return fams, tf, filters, style


def briefing(syms: list | None = None) -> str:
    log_event("briefing", "", "read the briefing")
    cur = current()
    day = cur["day"]
    todo = [s for s in (syms or cur.get("tickers") or []) if s not in delivered(day)]
    lines = [f"Hunt for trading day {day}. Tickers still to do in this session: {', '.join(todo) or 'none'}.",
             f"Per ticker: evolve (max {MAX_TRIES} tries), then submit the best try as a blueprint. Families: "
             + ", ".join(evolve.FAMILIES)]
    hist = history()
    fam_score = {}
    for h in hist:
        k = "+".join(sorted(h.get("families", []))) + f"@{h.get('tf', '1d')}"
        fam_score.setdefault(k, []).append(h.get("margin") or 0)
    if fam_score:
        top = sorted(fam_score.items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))[:8]
        lines.append("Best family combinations so far (avg margin over the champion): " + "; ".join(
            f"{k} {sum(v) / len(v):+.1f} ({len(v)}x)" for k, v in top))
    for s in todo:
        data = backtest.data_for(s)
        ch = gadgets.champion(s)
        past = history(s, 3)
        lines.append(f"- {kinds.identity(s)}\n  timeframes with enough history: {', '.join(usable_tfs(data)) or 'none'}; champion: "
                     f"{ch['gid']} {ch.get('title', '')}"
                     + ("; earlier winners: " + "; ".join(
                         f"{p['day']} {p.get('blueprint') or p.get('title', '?')} [{p.get('tf')}] {'+'.join(p.get('families', []))} "
                         f"score {p.get('score')} (champion {p.get('champion_score')})" for p in past) if past else ""))
    return "\n".join(lines)


def chart(sym: str) -> str:
    log_event("chart", sym, "read the chart")
    data = backtest.data_for(sym)
    out = [kinds.identity(sym), f"{sym.upper()} chart summary"]
    for tf in recipes.TFS:
        b = data.get(tf)
        if not b or len(b) < 30:
            continue
        S = recipes.Series(b, tf)
        n = len(b) - 1

        def last(name, **p):
            v = S.ind({"ind": name, **{k: p.get(k, df) for k, (_, _, df, _) in ta.IND[name][0].items()}})[n]
            return None if v is None else round(v, 2)
        e20, e50 = last("ema", period=20), last("ema", period=50)
        ret = (S.c[n] / S.c[0] - 1) * 100
        out.append(f"[{tf}] {len(b)} bars {b[0]['date'][:10]}..{b[-1]['date'][:10]} | close {S.c[n]:.2f} "
                   f"({ret:+.1f}% over the window) | ema20 {e20} ema50 {e50} | supertrend "
                   f"{'up' if last('supertrend') == 1 else 'down'} | adx {last('adx')} | rsi {last('rsi')} | "
                   f"bb%b {last('bb_pctb')} | atr% {last('atr_pct')} | macd hist {last('macd_hist')}")
    return "\n".join(out) if len(out) > 1 else f"{sym}: no bars in the archive"


def _summary(res: dict) -> str:
    f, o = res["full"], res["out_of_sample"]
    return (f"score {f['score']} (return {f['total_return_pct']}%, max dd {f['max_drawdown_pct']}%, {f['trades']} trades, "
            f"win {f['win_rate']}%, buy&hold {f['buy_hold_pct']}%) | out-of-sample {o['score']} ({o['trades']} trades)")


def do_evolve(sym: str, fams: list, tf: str = "1d", filters: list | None = None, style: str = "free") -> str:
    if source() in ("fox", "user", "warden"):              # the Fox, you and the Warden's chat breed in the lab: no quota
        rec = lab_evolve(sym, fams, tf, filters or [], style, by=source())
        return _lab_summary(rec)
    sym = sym.upper()
    day = current()["day"]
    h = hunt(day, sym)
    if h.get("named"):
        return f"{sym} is already done for {day}."
    if len(h["tries"]) >= MAX_TRIES:
        return f"{sym}: {MAX_TRIES} tries used; name and submit the best one with `workshop submit {sym} ...`."
    data = backtest.data_for(sym)
    ok = usable_tfs(data)
    try:
        fams, tf, filters, style = plan_setup(fams, tf, filters, style, ok)
    except ValueError as e:
        return f"{sym}: {e}"
    if tf not in ok:
        return f"{sym}: {tf} has too little history yet (usable: {', '.join(ok) or 'none'})."
    ancestors = [p["recipe"] for p in history(sym, 5) if p.get("recipe")]
    ancestors += [p["recipe"] for p in sorted(history(None, 60), key=lambda p: -(p.get("margin") or 0))[:3]
                  if p.get("recipe")]
    try:
        log_event("evolve", sym, f"breeding from {'+'.join(fams)} on {tf}" + (f" filtered by {','.join(filters)}" if filters else "")
                  + (f", style {style}" if style != "free" else ""), state="running")
        out = evolve.evolve(data, evolve.Seed(fams, tf, filters, style), ancestors=ancestors)
    except ValueError as e:
        log_event("evolve", sym, f"refused: {e}", state="error")
        return f"{sym}: {e}"
    r = out["recipe"]
    if not r:
        return f"{sym}: nothing survived; try other families."
    du = gadgets.duel(r, sym, data)
    try_ = {"recipe": r, "families": fams, "tf": tf, "filters": filters, "style": style,
            "fitness": out["fitness_by_generation"], "top": out["top"], "by": source(),
            "generations": out["generations"],
            "evaluated": out["evaluated"], "score": du["challenger"]["full"]["score"] if du["challenger"] else None,
            "oos": du["challenger"]["out_of_sample"]["score"] if du["challenger"] else None,
            "trades": du["challenger"]["full"]["trades"] if du["challenger"] else 0,
            "oos_trades": du["challenger"]["out_of_sample"]["trades"] if du["challenger"] else 0,
            "champion_score": du["champion"]["full"]["score"] if du["champion"] else None,
            "margin": du.get("margin"), "beats": du.get("beats"), "rules": recipes.describe(r), "ts": _now(),
            **({"sessions": out["sessions"]} if out.get("sessions") else {}),
            **({"hours": out["hours"]} if out.get("hours") else {})}
    h["tries"].append(try_)
    rank = lambda t: (bool(t.get("beats")), t.get("oos") or -1e9, t.get("score") or -1e9)
    h["best"] = max(h["tries"], key=rank)
    _save_hunt(h)
    log_event("evolved", sym, f"{out['evaluated']} strategies, {out['generations']} generations: score {try_['score']} vs "
              f"champion {try_['champion_score']}" + (" — BEATS the champion" if du["beats"] else ""),
              state="done", try_index=len(h["tries"]) - 1, beats=bool(du["beats"]))
    ch = gadgets.champion(sym)
    return (f"{sym} try {len(h['tries'])}/{MAX_TRIES}: {out['generations']} generations, {out['evaluated']} strategies "
            f"bred in {out['seconds']}s.\nWinner: {try_['rules']}\n" + _sessions_line(out.get("sessions"))
            + _hours_line(out.get("hours"))
            + f"{_summary(du['challenger']) if du['challenger'] else 'no result'}\n"
            f"vs champion {ch['gid']} {ch.get('title', '')} on the same window: score {try_['champion_score']}"
            f" -> {'BEATS the champion' if du['beats'] else 'does not beat the champion'} (margin {du.get('margin')}).\n"
            f"Best try so far: {h['best']['rules']}. When done, name and explain it: workshop submit {sym} \"<Name>\" \"<explanation for the Fox>\"")


# ---------------- blueprints: the owl's research, handed to the Fox ----------------

def blueprints(sym: str | None = None, status: str | None = None) -> list:
    try:
        bps = json.loads(BLUEPRINTS.read_text())
    except (OSError, ValueError):
        bps = []
    return [b for b in bps if (not sym or b["symbol"] == sym.upper()) and (not status or b["status"] == status)]


def _save_blueprints(bps: list):
    BLUEPRINTS.parent.mkdir(parents=True, exist_ok=True)
    BLUEPRINTS.write_text(json.dumps(bps[-600:], indent=1))
    try:
        hall_update(bps)                                 # the best finds outlive the 600-blueprint window
    except Exception:
        pass


# ---------------- hall of fame: the best strategies the Warden ever found ----------------
# Blueprints are kept for the last 600 only (about nine nights), so the best of them are copied here for good,
# with the crowned items' own backtests. Ranked by edge (score minus the score of what traded that ticker when it
# was found): raw scores are not comparable between tickers and bar sizes, edges are.
HALL = BLUEPRINTS.with_name("hall_of_fame.json")       # for the apps' change check; code uses _hall_file()
HALL_KEEP = 300


def _hall_file():
    return BLUEPRINTS.with_name("hall_of_fame.json")   # beside the blueprints (a test's tmp blueprints, a tmp hall)
_NAMING = ("title", "name", "kind", "lore", "idea")


def _hall_key(e: dict) -> str:
    r = {k: v for k, v in (e.get("recipe") or {}).items() if k not in _NAMING}
    return e["symbol"] + "|" + json.dumps(r, sort_keys=True)


def _hall_from_bp(b: dict) -> dict | None:
    if b.get("score") is None or b.get("champion_score") is None:
        return None
    f = ((b.get("stats") or {}).get("strategy") or {}).get("full") or {}
    return {"src": b["id"], "symbol": b["symbol"], "title": b.get("title") or b["id"], "kind": b.get("kind"),
            "tf": b.get("tf") or (b.get("recipe") or {}).get("tf"), "found": b.get("day"), "score": b["score"],
            "champion_score": b["champion_score"], "edge": round(b["score"] - b["champion_score"], 2),
            "oos": b.get("oos"), "trades": b.get("trades"), "oos_trades": b.get("oos_trades"),
            "ret": f.get("total_return_pct"), "bh": f.get("buy_hold_pct"), "win": f.get("win_rate"),
            "dd": f.get("max_drawdown_pct"), "beats": bool(b.get("beats")), "comment": (b.get("comment") or "")[:400],
            "recipe": b.get("recipe") or {}}


def _hall_from_items() -> list:
    """Crowned and waiting enchanted items, from their own backtests on the ticker they were made for."""
    from dreadfox import gadgets
    d = gadgets.load()
    out = []
    for a in d["assign"].values():
        bt = a.get("backtest") or {}
        f, o = bt.get("full") or {}, bt.get("oos") or {}
        if f.get("score") is None or bt.get("baseline_score") is None:
            continue
        r = d["recipes"].get(a["gid"], {}).get("recipe", {})
        out.append({"src": a["gid"], "symbol": a["symbol"], "title": r.get("title") or r.get("name") or a["gid"],
                    "kind": r.get("kind"), "tf": r.get("tf"),
                    "found": str((a.get("crowned") or {}).get("at") or a.get("since") or bt.get("ts") or "")[:10],
                    "score": f["score"], "champion_score": bt["baseline_score"],
                    "edge": round(f["score"] - bt["baseline_score"], 2), "oos": o.get("score"),
                    "trades": f.get("trades"), "oos_trades": o.get("trades"), "ret": f.get("total_return_pct"),
                    "bh": f.get("buy_hold_pct"), "win": f.get("win_rate"), "dd": f.get("max_drawdown_pct"),
                    "beats": bool(bt.get("beats", True)), "comment": (r.get("lore") or "")[:400], "recipe": r})
    return out


def _hall_load() -> list:
    try:
        return json.loads(_hall_file().read_text())
    except (OSError, ValueError):
        return []


def hall_update(bps: list | None = None) -> list:
    """Merge new finds into the hall (one entry per strategy and ticker, its best result kept)."""
    best = {_hall_key(e): e for e in _hall_load()}
    new = [x for x in (_hall_from_bp(b) for b in (blueprints() if bps is None else bps)) if x]
    try:
        new += _hall_from_items()
    except Exception:
        pass
    for e in new:
        k = _hall_key(e)
        e["hid"] = f"{e['src']}#{_short(k)}"
        old = best.get(k)
        if old is None or e["edge"] >= old["edge"] or e["src"] == old["src"]:
            if old and old.get("found") and e.get("found"):
                e["found"] = min(old["found"], e["found"])      # first found, not last re-found
            best[k] = e
    rows = sorted(best.values(), key=lambda e: -e["edge"])[:HALL_KEEP]
    for e in rows:
        e.setdefault("hid", f"{e['src']}#{_short(_hall_key(e))}")
    f = _hall_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rows, indent=1))
    return rows


def _short(text: str) -> str:
    import hashlib
    return hashlib.sha1(text.encode()).hexdigest()[:6]


def hall_entry(hid: str) -> dict | None:
    return next((e for e in _hall_load() if e.get("hid") == hid), None)


def hall(limit: int = 25, tf: str | None = None) -> list:
    """The top strategies ever found: those that beat the ticker's champion when found (also out-of-sample) with
    enough trades to judge (the crowning bar's trade counts), best edge first, optionally on one bar size, with
    where each one stands now (waiting, crowned, ON on its ticker, ...). Daily strategies are tested on years of
    history and intraday ones on weeks, so their edges are not on the same scale: filter by tf to compare."""
    from dreadfox import gadgets
    rows = hall_update() if not _hall_file().exists() else _hall_load()
    bps = {b["id"]: b for b in blueprints()}
    d = gadgets.load()
    champs = gadgets.champions()
    out = []
    for e in rows:
        _, min_trades, min_oos = gadgets.evidence_bar(e.get("tf"))
        if (e.get("trades") or 0) < min_trades or (e.get("oos_trades") or 0) < min_oos or not e.get("beats"):
            continue
        if tf and e.get("tf") != tf:
            continue
        e = dict(e)
        b = bps.get(e["src"])
        a = d["assign"].get(f"{e['src']}|{e['symbol']}") if e["src"].startswith("G-") else None
        if a:
            e["status"] = {"deployed": "ON", "live": "in the arsenal"}.get(a["stage"], a["stage"])
            if champs.get(e["symbol"], {}).get("gid") == e["src"]:
                e["status"] += " ♛"
        elif b:
            e["status"] = {"crowned": "crowned", "forged": "forged"}.get(b["status"], "qualifies: not crowned yet")
            same = _hall_key({"symbol": b["symbol"], "recipe": b.get("recipe")}) == _hall_key(e)
            e["crownable"] = b["status"] == "new" and same       # a re-hunt reuses the id for another strategy
            if not same:
                e["status"] = "found " + str(e.get("found") or "") + " (re-hunted since)"
        else:
            e["status"] = "found " + str(e.get("found") or "")
        out.append(e)
        if len(out) >= limit:
            break
    return out


def _mark_blueprint(bid: str, **kw):
    bps = blueprints()
    for b in bps:
        if b["id"] == bid:
            b.update(kw)
    _save_blueprints(bps)


def stats(recipe: dict, sym: str, data: dict | None = None) -> dict:
    """The numbers a person needs to judge a strategy on a ticker: full history, in-sample, out-of-sample,
    and the ticker's champion on the same stretch."""
    data = data or backtest.data_for(sym)
    du = gadgets.duel(recipe, sym, data)
    keys = ("trades", "win_rate", "avg_trade_pct", "total_return_pct", "max_drawdown_pct", "profit_factor",
            "buy_hold_pct", "exposure_pct", "avg_bars", "score", "from", "to", "open")
    out = {}
    for name, res in (("strategy", du.get("challenger")), ("champion", du.get("champion"))):
        if res:
            out[name] = {part: {k: res[part].get(k) for k in keys} for part in ("full", "in_sample", "out_of_sample")}
    out["champion_title"] = gadgets.champion(sym).get("title")
    return out


def blueprint_line(b: dict) -> str:
    """One blueprint as the Fox reads it: name and kind, evidence, the full indicator set and exits, the owl's words."""
    f = ((b.get("stats") or {}).get("strategy") or {}).get("full") or {}
    o = ((b.get("stats") or {}).get("strategy") or {}).get("out_of_sample") or {}
    thin = (b.get("trades") or 0) < 5 or not b.get("oos_trades")
    return (f"{b['id']}  {kinds.icon(b.get('kind'))} “{b.get('title', '?')}” ({kinds.name_of(b.get('kind'))}) on "
            f"{b['symbol']}, {b.get('tf')} bars, {b['status']}{' → ' + b['gadget'] if b.get('gadget') else ''}\n"
            f"  evidence: {b.get('trades', '?')} trades ({b.get('oos_trades', '?')} out-of-sample){' THIN' if thin else ''}; "
            f"return {f.get('total_return_pct', '?')}% vs buy & hold {f.get('buy_hold_pct', '?')}%; win rate "
            f"{f.get('win_rate', '?')}%; avg trade {f.get('avg_trade_pct', '?')}%; max drawdown "
            f"{f.get('max_drawdown_pct', '?')}%; out-of-sample return {o.get('total_return_pct', '?')}%; score "
            f"{b.get('score')} vs champion {b.get('champion_score')}{' (BEATS it)' if b.get('beats') else ''}; "
            f"history {str(f.get('from', ''))[:10]} to {str(f.get('to', ''))[:10]}\n"
            f"  indicators & exits: {b.get('rules')}\n"
            f"  bred from: {'+'.join(b.get('families') or [])}"
            + (f", trend filter {','.join(b['filters'])}" if b.get("filters") else "")
            + (f", style {b['style']}" if b.get("style", "free") != "free" else "") + "\n"
            f"  the owl: {b.get('comment') or '-'}")


def blueprint_detail(bid: str) -> str:
    """Everything about one blueprint: identity, evidence by period, recent trades, and the exact recipe (JSON) to
    edit and `workshop test`."""
    b = next((x for x in blueprints() if x["id"] == bid), None)
    if not b:
        return f"no blueprint {bid}"
    out = [kinds.identity(b["symbol"]), blueprint_line(b), "", "evidence by period:"]
    st = b.get("stats") or stats(b["recipe"], b["symbol"])
    for who, part, label in (("strategy", "full", "whole history"), ("strategy", "in_sample", "in-sample (bred on)"),
                             ("strategy", "out_of_sample", "out-of-sample (unseen)"),
                             ("champion", "full", f"champion {st.get('champion_title', '')}, same stretch")):
        r = (st.get(who) or {}).get(part) or {}
        out.append(f"  {label}: {r.get('trades', 0)} trades, return {r.get('total_return_pct')}%, win rate "
                   f"{r.get('win_rate')}%, max drawdown {r.get('max_drawdown_pct')}%, buy & hold {r.get('buy_hold_pct')}%"
                   + (f", open {r['open']['unrealized_pct']}%" if r.get("open") else ""))
    st_ = backtest.settings()
    m = backtest.run(b["recipe"], backtest.data_for(b["symbol"]), start=backtest.WARMUP, oath=st_["oath"],
                     min_lock_pct=st_["min_lock_pct"], cost_bps=st_["cost_bps"], hours=backtest.hours_of(b["recipe"], st_),
                     ext_cost_bps=st_["ext_cost_bps"])
    out.append("last trades:")
    for t in m["trade_list"][-8:]:
        out.append(f"  {t['in'][:16]} @ {t['px_in']} → {t['out'][:16]} @ {t['px_out']}: {t['ret_pct']:+.2f}% "
                   f"({t['bars']} bars, {t['why']})")
    out.append("recipe (edit this and run `workshop test SYM '<json>'`):")
    out.append(json.dumps({k: v for k, v in b["recipe"].items() if k in ("tf", "entry", "exit")}, separators=(",", ":")))
    return "\n".join(out)


def universe_symbols() -> list:
    """Every ticker the owl studies: tradable ones plus new ones awaiting review (not ones the user switched off)."""
    return sorted(t for t, a in game.cfg().get("assets", {}).items()
                  if not a.get("unknown") and (a.get("enabled", True) or a.get("added_by")))


def cross_check(recipe: dict, origin: str, syms: list | None = None, cache: dict | None = None) -> list:
    """Does a strategy bred for one ticker also work on the others? Backtests it on every other ticker that has
    enough history at its timeframe; returns the tickers where it beats that ticker's champion (same history,
    also out-of-sample, enough trades), best first. cache: {"data": {}, "champ": {}} shared across calls."""
    cache = cache if cache is not None else {}
    data_c, champ_c = cache.setdefault("data", {}), cache.setdefault("champ", {})
    tf = recipe.get("tf", "1d")
    st = backtest.settings()
    fits = []
    for s in syms or universe_symbols():
        if s == origin.upper():
            continue
        if s not in data_c:
            data_c[s] = backtest.data_for(s)
        data = data_c[s]
        if tf not in usable_tfs(data):
            continue
        try:
            du = gadgets.duel(recipe, s, data, st, champ_c)
        except Exception:
            continue
        if du.get("beats"):
            f, o = du["challenger"]["full"], du["challenger"]["out_of_sample"]
            fits.append({"symbol": s, "score": f["score"], "champion_score": du["champion"]["full"]["score"],
                         "margin": du["margin"], "oos": o["score"], "trades": f["trades"], "oos_trades": o["trades"],
                         "return_pct": f["total_return_pct"], "max_dd": f["max_drawdown_pct"]})
    return sorted(fits, key=lambda x: -(x["margin"] or 0))


def cross_check_blueprints(day: str, log=lambda m: None) -> int:
    """Cross-check every blueprint of `day` that hasn't been checked yet. Returns how many were checked."""
    bps = blueprints()
    cache, n = {}, 0
    for b in bps:
        if b["day"] != day or "fits" in b:
            continue
        b["fits"] = cross_check(b["recipe"], b["symbol"], cache=cache)
        b["fits_checked"] = _now()
        n += 1
        if b["fits"]:
            log_event("crosscheck", b["symbol"], f"{b.get('title', b['id'])} also works on "
                      + ", ".join(f["symbol"] for f in b["fits"][:8]), by="hunt", beats=True)
    _save_blueprints(bps)
    return n


def submit(sym: str, title: str, explanation: str = "", kind: str | None = None) -> str:
    """The owl names tonight's best try for SYM (an enchanted item; its kind follows the ticker's asset type)
    and hands it to the Fox as a blueprint."""
    sym = sym.upper()
    day = current()["day"]
    h = hunt(day, sym)
    if not h.get("best"):
        return f"{sym}: evolve a strategy first."
    if h.get("named"):
        return f"{sym} is already submitted for {day}."
    kind = kinds.kind_for(sym)
    title = title.strip()[:60]
    if not title:
        return "give it a name"
    b = h["best"]
    bid = f"B-{day}-{sym}"
    taken = {x["id"]: x for x in blueprints()}
    n = 2
    while bid in taken and taken[bid]["status"] != "new":      # the Fox already used it: keep it, add a fresh one
        bid = f"B-{day}-{sym}-{n}"
        n += 1
    bp = {"id": bid, "day": day, "symbol": sym, "recipe": b["recipe"], "families": b.get("families"),
          "tf": b.get("tf"), "filters": b.get("filters"), "style": b.get("style", "free"), "score": b.get("score"),
          "oos": b.get("oos"), "champion_score": b.get("champion_score"), "margin": b.get("margin"),
          "beats": b.get("beats"), "rules": b.get("rules"), "title": title, "kind": kind,
          "comment": explanation.strip()[:400], "by": source(), "trades": b.get("trades"), "oos_trades": b.get("oos_trades"),
          "stats": stats(b["recipe"], sym),
          "status": "new", "ts": _now()}
    bps = [x for x in blueprints() if x["id"] != bp["id"]] + [bp]
    _save_blueprints(bps)
    h["named"] = {"blueprint": bp["id"], "title": title, "kind": kind, "comment": bp["comment"], "ts": _now()}
    _save_hunt(h)
    log_event("submit", sym, f"{title} ({kinds.table()[kind][0]}, {bp['id']}): {bp['comment']}", beats=bool(bp["beats"]))
    return (f"{title} ({kinds.label(kind)}) handed to the Fox as blueprint {bp['id']} for {sym}: score {bp['score']} vs champion "
            f"{bp['champion_score']}" + (" (beats it)." if bp["beats"] else " (the champion holds)."))


def lab_run(lid: str) -> dict:
    try:
        return json.loads((LAB / f"{lid}.json").read_text())
    except (OSError, ValueError):
        raise ValueError(f"no lab run {lid}")


def propose(lid: str, title: str, explanation: str = "") -> str:
    """The Warden (in chat with the user) hands one of his lab runs to the Fox as a blueprint. It joins the current
    hunt's line-up (same day), so the cross-check and the Fox's forge treat it like a hunted strategy."""
    rec = lab_run(lid)
    sym = rec["symbol"]
    title = title.strip()[:60]
    if not title:
        return "give it a name"
    if any(b.get("lab") == lid for b in blueprints()):
        return f"{lid} is already a blueprint."
    day = current()["day"]
    kind = kinds.kind_for(sym)
    taken = {x["id"] for x in blueprints()}
    n, bid = 1, f"B-{day}-{sym}-W1"
    while bid in taken:
        n += 1
        bid = f"B-{day}-{sym}-W{n}"
    bp = {"id": bid, "day": day, "symbol": sym, "recipe": rec["recipe"], "families": rec.get("families"),
          "tf": rec.get("tf"), "filters": rec.get("filters"), "style": rec.get("style", "free"), "score": rec.get("score"),
          "oos": rec.get("oos"), "champion_score": rec.get("champion_score"), "margin": rec.get("margin"),
          "beats": rec.get("beats"), "rules": rec.get("rules"), "title": title, "kind": kind,
          "comment": explanation.strip()[:400], "by": "warden-chat", "lab": lid, "trades": rec.get("trades"),
          "oos_trades": rec.get("oos_trades"), "stats": stats(rec["recipe"], sym), "status": "new", "ts": _now()}
    _save_blueprints(blueprints() + [bp])
    log_event("submit", sym, f"{title} ({kinds.table()[kind][0]}, {bid}, from a chat with the user): {bp['comment']}",
              beats=bool(bp["beats"]))
    try:                                                   # straight to the Fox's forge, not the next hunt
        from dreadfox import warden_study
        started = warden_study.forge_proposals()
    except Exception:
        started = False
    _, mt, mo = gadgets.evidence_bar(bp["tf"])
    thin = (bp.get("trades") or 0) < mt or (bp.get("oos_trades") or 0) < mo
    return (f"{title} ({kinds.label(kind)}) handed to the Fox as blueprint {bid} for {sym}: score {bp['score']} vs "
            f"champion {bp['champion_score']}" + (" (beats it)." if bp["beats"] else " (the champion holds).")
            + (f" Too few trades to be crowned on {bp['tf'] or '1d'} bars: {bp.get('trades')} ({bp.get('oos_trades')} "
               f"out-of-sample); the bar is {mt} ({mo})." if thin else "")
            + (" The Fox's forge started on it now." if started else
               " The Fox's forge takes it as soon as the running forge or hunt is done (the watcher checks every few "
               "minutes)."))


# ---------------- the lab: your own evolutions from the app (no quota, no tries used) ----------------

def _sessions_line(sess: dict | None) -> str:
    """Both versions of a strategy, when it was bred / tested on regular-hours AND around-the-clock indicators."""
    if not sess or len(sess) < 2:
        return ""
    parts = []
    for name, x in sess.items():
        label = "regular-hours indicators" if name == "regular" else "24h indicators (pre-market, after-hours, overnight)"
        if x.get("error"):
            parts.append(f"{label}: {x['error']}")
            continue
        sw = x.get("same_window") or {}
        parts.append(f"{label}: score {x['score']} (out-of-sample {x['oos']}), {x['trades']} trades "
                     f"({x['oos_trades']} out-of-sample) from {str(x['from'])[:10]}"
                     + (f"; on the common window from {str(sw['since'])[:10]}: score {sw['score']}, out-of-sample {sw['oos']}"
                        if sw else ""))
    return "Both sessions tried — " + " | ".join(parts) + "\n"


def _hours_line(h: dict | None) -> str:
    """Both trading-hours versions of a strategy: regular hours only, and outside them too."""
    if not h or len(h) < 2:
        return ""
    lab = {"regular": "trading regular hours only", "24h": "trading outside regular hours too"}
    return "Both trading hours tried — " + " | ".join(
        f"{lab[k]}: score {v['score']} (out-of-sample {v['oos']}), {v['trades']} trades ({v['oos_trades']} "
        "out-of-sample)" for k, v in h.items()) + "\n"


def compare_sessions(recipe: dict, data: dict, st: dict | None = None) -> tuple[dict, dict | None]:
    """A hand-made recipe on intraday bars: backtest it with regular-hours AND around-the-clock indicators (when
    the setting is on and those bars exist) and keep the better on the same calendar window. (recipe, sessions)."""
    from dreadfox import bars
    tfs = set(recipes.timeframes(recipe))
    if not bars.ext_on() or not any(t != "1d" and f"24h:{t}" in data for t in tfs):
        return recipe, None
    st = st or backtest.settings()
    cands = {"regular": recipes.validate({**recipe, "session": "regular"}),
             "24h": recipes.validate({**recipe, "session": "24h"})}
    res = {k: backtest.evaluate(r, data, st) for k, r in cands.items()}
    ok = {k: v for k, v in res.items() if v}
    if len(ok) < 2:
        k = next(iter(ok), "regular")
        return cands[k], None
    since = max(str(v["full"]["from"]) for v in ok.values())
    fair = {k: backtest.evaluate(cands[k], data, st, since=since, min_bars=3) or ok[k] for k in ok}
    win = max(ok, key=lambda k: (fair[k]["out_of_sample"]["score"], fair[k]["full"]["score"]))
    sess = {k: {"rules": recipes.describe(cands[k]), "score": v["full"]["score"], "oos": v["out_of_sample"]["score"],
                "trades": v["full"]["trades"], "oos_trades": v["out_of_sample"]["trades"], "from": v["full"]["from"],
                "same_window": {"since": since, "score": fair[k]["full"]["score"], "oos": fair[k]["out_of_sample"]["score"]}}
            for k, v in ok.items()}
    return cands[win], sess


def _span(rec: dict) -> str:
    """How long the test window was, with a warning when it is short for judging a strategy."""
    try:
        a = datetime.fromisoformat(str(rec["from"]).replace("Z", "+00:00")[:25] if "T" in str(rec["from"]) else str(rec["from"]))
        b = datetime.fromisoformat(str(rec["to"]).replace("Z", "+00:00")[:25] if "T" in str(rec["to"]) else str(rec["to"]))
        days = (b - a).days + 1
    except (ValueError, TypeError, KeyError):
        return "span unknown"
    return f"{days} calendar days" + (" — SHORT HISTORY: see `bars coverage SYM`; a coarser timeframe has more" if days < 30 else "")


def _lab_summary(rec: dict) -> str:
    return (f"{rec['id']} ({rec['symbol']}): {rec['evaluated']} strategies, {rec['generations']} generations.\n"
            f"Winner: {rec['rules']}\n" + _sessions_line(rec.get("sessions")) + _hours_line(rec.get("hours"))
            + (f"tested {str(rec['from'])[:16]} to {str(rec['to'])[:16]} ({_span(rec)}; out-of-sample from "
               f"{str(rec.get('oos_from'))[:16]}); return {rec.get('ret')}% vs buy & hold {rec.get('bh')}%, max drawdown "
               f"{rec.get('dd')}%, win rate {rec.get('win')}%\n" if rec.get("from") else "")
            + 
            f"trades {rec.get('trades', '?')} ({rec.get('oos_trades', '?')} out-of-sample)"
            + (" THIN EVIDENCE" if (rec.get("trades") or 0) < gadgets.evidence_bar(rec.get("tf"))[1]
               or (rec.get("oos_trades") or 0) < gadgets.evidence_bar(rec.get("tf"))[2] else "")
            + f"; score {rec['score']} (out-of-sample {rec['oos']}) vs the champion "
            f"({gadgets.champion(rec['symbol']).get('title') or 'Fox Classic'}) {rec['champion_score']} on the same bars -> "
            + ("BEATS the champion" if rec["beats"] else "the champion holds") + "\n" + _real_line(rec)
            + (f"\nREAL MONEY BEATS THE CHAMPION: by the user's standing rule hand it to the Fox NOW, without asking: "
               f"workshop propose {rec['id']} \"<Name>\" \"<explanation>\""
               if source() == "warden" and (rec.get("real") or {}).get("beats") else
               f"\nIf the user agrees, hand it to the Fox: workshop propose {rec['id']} \"<Name>\" \"<explanation>\""
               if source() == "warden" else
               f"\nForge it: workshop forge {rec['id']} {rec['symbol']} \"<Name>\" \"<lore>\""))


def _real_line(rec: dict) -> str:
    """The dollar replay: what running it as an item would really have made vs the champion on the same days."""
    r = rec.get("real")
    if not r:
        return "real-money replay: not available (no account HP saved)"
    a, b = r["challenger"], r["champion"]
    held = (f", incl. {a['open_shares']} shares still held at ${a['open']:+,.2f}" if a.get("open_shares") else "")
    return (f"real-money replay at today's item size (${r['budget']:,.0f} per buy, whole shares, costs, open trades at "
            f"the last price): ${a['dollars']:+,.2f} from {a['trades']} trades{held} vs the champion "
            f"${b['dollars']:+,.2f} on the same days -> " + ("MAKES MORE: goes to the Fox's forge" if r["beats"]
                                                              else "the champion made as much or more"))


def auto_handoff(since_ts: str) -> list:
    """The user's rule: a lab run of the Warden's (chat) that made more real money than the champion goes to the
    Fox's forge. Hands over any from this turn the Warden didn't propose himself (named by the code)."""
    done = {b.get("lab") for b in blueprints()}
    out = []
    for f in sorted(LAB.glob("L-*.json")) if LAB.exists() else []:
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if (rec.get("by") != "warden" or str(rec.get("ts", "")) < since_ts or rec["id"] in done
                or not (rec.get("real") or {}).get("beats")):
            continue
        r = rec["real"]
        name = f"{rec['symbol']} {rec.get('tf') or '1d'} Warden's Find {rec['id'][-4:]}"
        why = (f"Handed over by the user's real-money rule: ${r['challenger']['dollars']:+,.2f} vs the champion's "
               f"${r['champion']['dollars']:+,.2f} on the same days at ${r['budget']:,.0f} per buy.")
        out.append(propose(rec["id"], name, why))
    return out


def _lab_save(sym: str, out: dict, by: str, data: dict | None = None) -> dict:
    du = gadgets.duel(out["recipe"], sym, data, budget=gadgets.live_budget(sym) or None)
    rec = {"id": f"L-{int(time.time() * 1000)}", "symbol": sym, "recipe": out["recipe"], "families": out.get("families"),
           "tf": out.get("tf"), "filters": out.get("filters", []), "style": out.get("style", "free"),
           "fitness": out.get("fitness_by_generation", []), "top": out.get("top", []),
           "generations": out.get("generations", 0), "evaluated": out.get("evaluated", 1), "seconds": out.get("seconds", 0),
           "score": du["challenger"]["full"]["score"] if du["challenger"] else None,
           "oos": du["challenger"]["out_of_sample"]["score"] if du["challenger"] else None,
           "trades": du["challenger"]["full"]["trades"] if du["challenger"] else 0,
           "oos_trades": du["challenger"]["out_of_sample"]["trades"] if du["challenger"] else 0,
           "champion_score": du["champion"]["full"]["score"] if du["champion"] else None,
           "margin": du.get("margin"), "beats": du.get("beats"), "rules": recipes.describe(out["recipe"]),
           "params": out.get("params"), "by": by, "ts": _now(), "real": gadgets.real_money(du),
           **({"sessions": out["sessions"]} if out.get("sessions") else {}),
           **({"hours": out["hours"]} if out.get("hours") else {})}
    f = (du["challenger"] or {}).get("full") or {}
    rec.update({"from": f.get("from"), "to": f.get("to"), "ret": f.get("total_return_pct"), "bh": f.get("buy_hold_pct"),
                "dd": f.get("max_drawdown_pct"), "win": f.get("win_rate"),
                "oos_from": ((du["challenger"] or {}).get("out_of_sample") or {}).get("from")})
    LAB.mkdir(parents=True, exist_ok=True)
    (LAB / f"{rec['id']}.json").write_text(json.dumps(rec, indent=1))
    log_event("evolved", sym, f"{rec['evaluated']} strategies, {rec['generations']} generations: score {rec['score']} vs "
              f"champion {rec['champion_score']}" + (" — BEATS the champion" if rec["beats"] else ""),
              by=by, state="done", lab=rec["id"], beats=bool(rec["beats"]))
    return rec


def lab_tune(sym: str, by: str = "fox") -> dict:
    """Tune Fox Classic (the Fox's own rules) for one ticker."""
    sym = sym.upper()
    data = backtest.data_for(sym)
    log_event("tune", sym, "tuning Fox Classic for this ticker", by=by, state="running")
    out = evolve.tune_classic(data)
    if not out["recipe"]:
        raise ValueError("tuning found nothing that trades")
    return _lab_save(sym, out, by, data)


def lab_test(sym: str, recipe: dict, by: str = "fox") -> dict:
    """Backtest an edited recipe (e.g. a blueprint with changes) against the champion."""
    sym = sym.upper()
    r = recipes.validate(recipe)
    log_event("test", sym, f"testing {recipes.describe(r)}", by=by, state="running")
    data = backtest.data_for(sym)
    if "session" not in recipe:                          # no session asked for: try both, keep the better
        r, sess = compare_sessions(r, data)
    else:
        sess = None
    hrs = None
    if "hours" not in recipe:                            # no trading hours asked for: try both, keep the better
        r, _, hrs = backtest.try_hours(r, data, backtest.settings())
    return _lab_save(sym, {"recipe": r, "tf": r.get("tf", "1d"), "families": ["custom"], "sessions": sess,
                           "hours": hrs}, by, data)


def crown(src: str, sym: str, why: str = "", by: str = "fox", title: str | None = None, lore: str | None = None,
          force: bool = False) -> str:
    """The Fox makes a blueprint (B-...), a lab run (L-..., needs a name) or a waiting item (G-...) the ticker's
    champion: allowed only if its backtest evidence clears the bar now. Then it is deployed."""
    sym = sym.upper()
    if src.startswith("G-"):
        g = src
    else:
        if src.startswith("B-"):
            bp = next((b for b in blueprints() if b["id"] == src), None)
            if not bp:
                raise ValueError(f"no blueprint {src}")
            r = {**bp["recipe"], "title": title or bp.get("title"), "kind": bp.get("kind") or kinds.kind_for(sym),
                 "lore": lore if lore is not None else bp.get("comment", ""), "name": title or bp.get("title")}
        else:
            f = LAB / f"{src}.json"
            if not f.exists():
                raise ValueError(f"no lab run {src}")
            if not (title or "").strip():
                raise ValueError("name your own strategy: workshop crown L-... SYM \"<Name>\" \"<why>\"")
            r = {**json.loads(f.read_text())["recipe"], "title": title.strip()[:60], "kind": kinds.kind_for(sym),
                 "lore": (lore or "").strip()[:300], "name": title.strip()[:60]}
        if not r.get("title"):
            raise ValueError("this blueprint has no name yet")
        g = gadgets.add_recipe(r, by="warden" if src.startswith("B-") else by)
        d = gadgets.load()
        d["recipes"][g]["blueprint"] = src if src.startswith("B-") else None
        gadgets.save(d)
    res = gadgets.crown_challenger(g, sym, why, by, force=force)
    if src.startswith("B-"):
        _mark_blueprint(src, status="crowned", gadget=g)
    t = gadgets.title(g)
    log_event("crown", sym, f"{t} ({g}) crowned on {sym}: {why}" + (" (pinned by the user)" if by == "user" else ""),
              by=by, gid=g, beats=bool(not force or (res.get("backtest") or {}).get("beats")))
    if res.get("note"):                                     # crowned on a ticker the Fox is not targeting now
        return (f"{t} ({g}) is now {sym}'s champion, kept OFF in the arsenal: {sym} is not a ticker you are targeting "
                "now (items targets)" + (f" (replaced {res['replaced']})" if res.get("replaced") not in (None, "classic") else ""))
    return (f"{t} ({g}) is now {sym}'s champion and deployed: the item watcher trades it from the next session"
            + (f" (replaced {res['replaced']})" if res.get("replaced") not in (None, "classic") else ""))


def crown_user(src: str, sym: str, why: str, confirm=lambda question: False, title: str | None = None) -> str:
    """The user's Crown button: crown normally; if the item does not clear the evidence bar, ask
    confirm(question) whether to crown it anyway and PIN it (the forge's automatic crowning then leaves it alone)."""
    try:
        return crown(src, sym, why, by="user", title=title)
    except ValueError as e:
        if "does not qualify" not in str(e):
            raise
        if not confirm(f"{e}\n\nCrown it anyway? It becomes {sym.upper()}'s champion, trades with real money, and is "
                       "PINNED: the evening forge will not replace it automatically and the Fox may not recall it. "
                       "You can crown another item there at any time."):
            raise
        return crown(src, sym, why, by="user", title=title, force=True)


def crown_qualifying(by: str = "fox", log=lambda m: None) -> list:
    """Trust the backtest: on every ticker, the best challenger that clears the evidence bar against the champion
    NOW is crowned and deployed. Challengers are the latest line-up's blueprints, waiting enchanted items and the
    ticker's former champions (re-tested here on fresh history, so a replaced champion can win its crown back).
    Returns [{symbol, src, title, score, champion_score, result}]."""
    gadgets.retest_all(force=True, log=log)
    for x in gadgets.recheck_champions(log):          # champions that no longer meet the bar step down first
        log(f"dethroned on {x['symbol']}: {x['title']} ({x['why']})")
    d = gadgets.load()
    pool = {}
    bps = blueprints()
    latest = max((b["day"] for b in bps), default=None)
    for b in bps:
        if b["status"] == "new" and b["day"] == latest:
            pool.setdefault(b["symbol"], []).append(("B", b["id"], b["recipe"], b.get("title") or b["id"]))
    for a in gadgets.challengers(d) + gadgets.formers(d):
        r = d["recipes"].get(a["gid"], {}).get("recipe")
        if r and not a.get("user_off"):                    # switched off by the user: stays off until the user says
            pool.setdefault(a["symbol"], []).append(("G", a["gid"], r, gadgets.title(a["gid"], d)))
    out, st, cache = [], backtest.settings(), {}
    for sym in sorted(pool):
        if gadgets.pinned(sym):
            log(f"{sym}: champion pinned by the user, automatic crowning skipped")
            continue
        try:
            data = backtest.data_for(sym)
        except Exception as e:
            log(f"{sym}: no bars ({e})")
            continue
        best = None
        for kind, src, r, t in pool[sym]:
            try:
                du = gadgets.duel(r, sym, data, st, cache)
            except Exception as e:
                log(f"{sym} {src}: {e}")
                continue
            if kind == "G":                                   # keep its latest evidence for the Enchanted Items page
                gadgets.add_candidate(src, sym, du, "re-checked at the forge")
            elif not du.get("beats"):
                _mark_blueprint(src, beats=False, shortfall=gadgets.shortfall(du))
            if du.get("beats") and (best is None or du["challenger"]["full"]["score"] > best[1]["challenger"]["full"]["score"]):
                best = ((kind, src, r, t), du)
        if not best:
            continue
        (kind, src, r, t), du = best
        why = (f"the backtest rule: score {du['challenger']['full']['score']} vs champion "
               f"{du['champion']['full']['score']} on the same history, {du['challenger']['full']['trades']} trades, "
               f"{du['challenger']['out_of_sample']['trades']} out-of-sample")
        try:
            msg = crown(src, sym, why, by=by)
        except ValueError as e:
            log(f"{sym} {src}: {e}")
            continue
        log(msg)
        out.append({"symbol": sym, "src": src, "title": t, "score": du["challenger"]["full"]["score"],
                    "champion_score": du["champion"]["full"]["score"], "result": msg})
    return out


def forge(src: str, sym: str, title: str | None = None, kind: str | None = None, lore: str | None = None,
          by: str = "fox", why: str = "") -> str:
    """Hand in a blueprint (B-..., keeps the owl's name unless one is given) or a lab run (L-..., needs a name)
    as a named challenger (an enchanted item waiting to be crowned)."""
    sym = sym.upper()
    bp = None
    if src.startswith("B-"):
        bp = next((b for b in blueprints() if b["id"] == src), None)
        if not bp:
            raise ValueError(f"no blueprint {src}")
        recipe, from_bp = bp["recipe"], src
        title, kind = title or bp.get("title"), kind or bp.get("kind")
        lore = lore if lore is not None else bp.get("comment", "")
    else:
        f = LAB / f"{src}.json"
        if not f.exists():
            raise ValueError(f"no lab run {src}")
        rec = json.loads(f.read_text())
        recipe, from_bp = rec["recipe"], rec.get("blueprint")
    kind = kind if kind in kinds.KINDS else kinds.kind_for(sym)
    if not (title or "").strip():
        raise ValueError("give it a name")
    lore = lore or ""
    r = {**recipe, "title": title.strip()[:60], "kind": kind, "lore": lore.strip()[:300], "name": title.strip()[:60]}
    g = gadgets.add_recipe(r, by=by)
    d = gadgets.load()
    d["recipes"][g]["blueprint"] = from_bp
    d["recipes"][g]["forged_by"] = by
    gadgets.save(d)
    res = gadgets.duel(r, sym)
    a = gadgets.add_candidate(g, sym, res, f"forged from {src}")
    if bp:
        _mark_blueprint(src, status="forged", gadget=g)
    log_event("forge", sym, f"{r['title']} ({kind}, {g}) from {src}: {r['lore']}", by=by, gid=g, stage=a["stage"])
    if a["stage"] != "candidate":
        return f"{r['title']} ({kind}, {g}) on {sym} is already {a['stage']}."
    return (f"{r['title']} ({kind}, {g}) is a challenger on {sym}: "
            + ("it qualifies; crown it to make it the champion." if res.get("beats")
               else f"it does not qualify yet ({gadgets.shortfall(res) or 'no result'})."))


def lab_evolve(sym: str, fams: list, tf: str, filters: list, style: str = "free", by: str = "user") -> dict:
    sym = sym.upper()
    data = backtest.data_for(sym)
    ok = usable_tfs(data)
    fams, tf, filters, style = plan_setup(fams, tf, filters, style, ok)
    if tf not in ok:
        raise ValueError(f"{sym}: {tf} has too little history yet (usable: {', '.join(ok) or 'none'})")
    log_event("evolve", sym, f"breeding from {'+'.join(fams)} on {tf}" + (f" filtered by {','.join(filters)}" if filters else "")
              + (f", style {style}" if style != "free" else ""), by=by, state="running")
    out = evolve.evolve(data, evolve.Seed(fams, tf, filters, style))
    if not out["recipe"]:
        raise ValueError("nothing survived; try other families")
    return _lab_save(sym, out, by, data)


def lab_runs() -> list:
    out = []
    for f in sorted(LAB.glob("L-*.json"), reverse=True)[:50] if LAB.exists() else []:
        try:
            out.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            pass
    return out


EXAMPLE_RECIPE = {"tf": "1d",
                  "entry": [{"block": "compare", "left": {"ind": "rsi", "period": 3}, "op": "<", "right": 15},
                            {"block": "compare", "left": {"ind": "close"}, "op": ">",
                             "right": {"ind": "sma", "period": 200}}],
                  "exit": {"trail_pct": 2, "exit_on": [{"block": "compare", "left": {"ind": "rsi", "period": 8},
                                                        "op": ">", "right": 70}]}}
_SMA = lambda n: {"ind": "sma", "period": n}
_CL = {"ind": "close"}
GATED_EXAMPLE = {"tf": "5m",
                 "entry": [{"block": "compare", "left": _CL, "op": ">", "right": _SMA(30)},
                           {"block": "compare", "left": _CL, "op": "<", "right": _SMA(78)},
                           {"block": "compare", "left": _CL, "op": "<", "right": _SMA(150)},
                           {"block": "compare", "left": _SMA(30), "op": "<", "right": _SMA(150)},
                           {"block": "compare", "left": _SMA(78), "op": "<", "right": _SMA(150)},
                           {"block": "trend", "ind": {"ind": "rsi", "period": 14}, "dir": "rising", "bars": 2}],
                 "exit": {"trail_pct": 2, "trail_after_pct": 3, "max_layers": 3, "exit_on": [
                     {"block": "armed", "arm": [{"block": "compare", "left": _CL, "op": ">", "right": _SMA(150)},
                                                {"block": "compare", "left": _CL, "op": ">", "right": _SMA(78)}],
                      "then": [{"block": "compare", "left": {"ind": "supertrend", "period": 10, "mult": 3},
                                "op": "crosses_below", "right": 0}]}]}}


def blocks() -> str:
    """The building blocks of a recipe, with a worked example: how the Fox turns the user's idea into one."""
    return (recipes.catalog() + "\n\nRecipe = {tf, entry: [1+ blocks, ALL must hold], exit: {levels..., exit_on: "
            "[blocks]}}. tf: " + ", ".join(recipes.TFS) + " (1d = daily bars). A block may take its own tf to read a "
            "higher timeframe (e.g. a 1h entry filtered by the daily trend).\n"
            "Example: \"buy when RSI(3) is under 15 in an uptrend (above the 200-day average), trail 2%, sell when "
            "RSI(8) is over 70\" =\n" + json.dumps(EXAMPLE_RECIPE) +
            "\nExample with a sell precondition: \"5m: buy when price is above the 30 SMA but below the 78 and 150, "
            "both the 30 and 78 under the 150, and RSI(14) rising over the last 2 bars; once price has been above the "
            "150 and the 78, sell when Supertrend turns down; plus a 2% trail that starts at +3%; keep buying the dips (up to 3 "
            "buys) until it sells\" =\n"
            + json.dumps(GATED_EXAMPLE) +
            "\n(Use {\"block\": \"all\", \"of\": [...]} in exit_on instead of armed when the precondition must hold "
            "at the same bar as the trigger. Supertrend is +1 in an uptrend and -1 in a downtrend, so 'turns down' = "
            "crosses_below 0. Ask the user which reading they mean when it is unclear.)"
            "\nTry it: workshop test SYM '<recipe json>'   Save it: workshop craft \"<Name>\" '<recipe json>' "
            "\"<lore>\" [SYM]")


def craft(title: str, recipe: dict, lore: str = "", sym: str | None = None, by: str = "fox") -> str:
    """Make the user's idea an enchanted item: the recipe is validated, saved as a named item (reusable on any
    ticker with `items use`, wherever its backtest beats that ticker's champion), backtested on SYM if given (a
    candidate there, crowned only if it clears the bar), and cross-checked on the whole universe."""
    if not (title or "").strip():
        raise ValueError("give it a name")
    r = recipes.validate(recipe)
    sym = sym.upper() if sym else None
    kind = kinds.kind_for(sym) if sym else (recipe.get("kind") if recipe.get("kind") in kinds.KINDS else "item")
    r = {**r, "title": title.strip()[:60], "name": title.strip()[:60], "kind": kind, "lore": (lore or "").strip()[:300]}
    g = gadgets.add_recipe(r, by=by)
    d = gadgets.load()
    d["recipes"][g]["crafted"] = {"by": by, "for": "the user's design", "at": _now()}
    gadgets.save(d)
    lines = [f"{title.strip()} ({g}) crafted: {recipes.describe(r)}"]
    if sym:
        res = gadgets.duel(r, sym)
        gadgets.add_candidate(g, sym, res, "crafted from the user's design")
        ch, cp = (res.get("challenger") or {}).get("full", {}), (res.get("champion") or {}).get("full", {})
        lines.append(f"{sym}: score {ch.get('score')} ({ch.get('trades')} trades) vs its champion {cp.get('score')}: "
                     + ("BEATS it (crown it with: workshop crown " + g + f" {sym} \"<why>\")" if res.get("beats")
                        else "does not beat it (" + (gadgets.shortfall(res) or "no result") + ")"))
    fits = cross_check(r, sym or "")
    d = gadgets.load()
    d["recipes"][g]["fits"], d["recipes"][g]["fits_checked"] = fits, _now()
    gadgets.save(d)
    lines.append("fits (beats the champion, also out-of-sample): "
                 + (", ".join(f"{f['symbol']} ({f.get('score')} vs {f.get('champion_score')})" for f in fits[:8])
                    if fits else "no ticker right now; the Warden re-tests it every night"))
    lines.append(f"use it on a ticker where it fits: items use {g} SYM \"<why>\"")
    log_event("craft", sym or "", f"{title.strip()} ({g}) crafted from the user's design; fits: "
              f"{', '.join(f['symbol'] for f in fits[:8]) or 'none yet'}", by=by, gid=g)
    return "\n".join(lines)


def lab_hand_in(lab_id: str, title: str, kind: str, lore: str) -> str:
    """You hand in a lab run from the app as a named challenger; returns what happened (qualifies or not)."""
    rec = json.loads((LAB / f"{lab_id}.json").read_text())
    return forge(lab_id, rec["symbol"], title, kind, lore, by="user")


def main(argv):
    cmd = argv[0] if argv else ""
    try:
        if cmd == "briefing":
            print(briefing([s.upper() for s in argv[1:]] or None))
        elif cmd == "blocks":
            print(blocks())
        elif cmd == "craft" and len(argv) > 2:          # craft "<Name>" '<recipe json>' ["<lore>"] [SYM]
            rest = argv[3:]
            sym = rest[-1] if rest and re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", rest[-1]) else None
            lore = " ".join(rest[:-1] if sym else rest)
            print(craft(argv[1], json.loads(argv[2]), lore, sym, by=source()))
        elif cmd == "families":
            print("\n".join(f"{k}: {v}" for k, v in evolve.FAMILIES.items()))
        elif cmd == "chart" and len(argv) > 1:
            print(chart(argv[1]))
        elif cmd == "evolve" and len(argv) > 2:
            tf = argv[argv.index("--tf") + 1] if "--tf" in argv else "1d"
            flt = argv[argv.index("--filter") + 1].split(",") if "--filter" in argv else []
            style = argv[argv.index("--style") + 1] if "--style" in argv else "free"
            print(do_evolve(argv[1], [f.strip() for f in argv[2].split(",") if f.strip()], tf, flt, style))
        elif cmd == "submit" and len(argv) > 2:
            rest = argv[3:]
            if rest and rest[0].lower() in ("item", "spell"):     # older form: the kind now follows the ticker
                rest = rest[1:]
            print(submit(argv[1], argv[2], " ".join(rest)))
        elif cmd == "propose" and len(argv) > 2:         # propose L-... "<Name>" "<explanation>"
            print(propose(argv[1], argv[2], " ".join(argv[3:])))
        elif cmd == "identity" and len(argv) > 1:
            print(kinds.identity(argv[1]))
        elif cmd == "blueprints":
            bps = blueprints(argv[1] if len(argv) > 1 else None)
            bps = [b for b in bps if b["status"] == "new"] if len(argv) == 1 else bps
            print("\n\n".join(blueprint_line(b) for b in bps) or "no new blueprints")
        elif cmd == "blueprint" and len(argv) > 1:
            print(blueprint_detail(argv[1]))
        elif cmd == "tune" and len(argv) > 1:
            print(_lab_summary(lab_tune(argv[1], by=source())))
        elif cmd == "test" and len(argv) > 2:
            print(_lab_summary(lab_test(argv[1], json.loads(argv[2]), by=source())))
        elif cmd == "crown-qualifying":
            res = crown_qualifying(by=source(), log=print)
            print(f"crowned {len(res)}: " + "; ".join(f"{x['symbol']} {x['title']}" for x in res) if res
                  else "no challenger clears the bar against its champion right now")
        elif cmd in ("crown", "forge") and len(argv) > 2:     # forge = old name: no paper trial any more
            if argv[1].startswith("L-"):                  # crown L-... SYM "<Name>" "<why>"
                print(crown(argv[1], argv[2], " ".join(argv[4:]), by=source(), title=argv[3] if len(argv) > 3 else None))
            else:                                         # crown B-...|G-... SYM "<why>"
                print(crown(argv[1], argv[2], " ".join(argv[3:]), by=source()))
        else:
            print(__doc__)
            return 2
    except Exception as e:                      # the owl gets a readable error, never a traceback
        print(f"error: {type(e).__name__}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
