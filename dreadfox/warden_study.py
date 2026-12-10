"""The Warden's hunt: while the market is closed, breed one new strategy for every ticker in the
universe before the next trading day, then stop. Runs every hour (dreadfox-warden.timer) and does
nothing while the market is open or once tonight's quota is met; Study now in the app forces a run.

Each run:
  1. save today's bars into the archive (dreadfox/bars.py); judge yesterday's vetoes
  2. hand the owl batches of tickers that still need tonight's strategy. He works with ONE tool,
     the workshop (dreadfox/workshop.py): reads the briefing (what won on earlier nights) and each
     chart, picks indicator families and timeframes, lets the evolution engine breed the best
     strategy, and submits it to the Fox as a BLUEPRINT with a one-line reason. He never creates
     gadgets: the Fox decides.
  3. any ticker he left undone gets an automatic evolution (submitted by the code) so the quota is met
  4. notes for the Fox (state/warden/notes.json) and a few words in chat
  5. the Fox's evening forge session starts (dreadfox/FOX_FORGE.md), once per trading day

  .venv/bin/python -m dreadfox.warden_study [--force] [--tickers MU,AU] [--no-model]
"""
import argparse
import fcntl
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime, timedelta, timezone

from dreadfox import backtest, bars, brain, evolve, game, gadgets, skin, workshop

DIR = game.STATE / "warden"
STATUS = DIR / "status.json"
LOGS = game.STATE.parent / "logs"
ROOT = game.STATE.parent.parent

PERSONA_BASE = ("You are the Warden: a stern old owl in gold spectacles who serves the Dread Fox, a trading agent, "
           "as his strategy researcher. Terse, a little archaic, exact with numbers. You never trade.")
PERSONA = skin.warden_persona(PERSONA_BASE)     # Overwatch in the Swifty skin


def _status(state: str, detail: str = "", **kw):
    DIR.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps({"state": state, "detail": detail, "ts": datetime.now(timezone.utc).isoformat(
        timespec="seconds"), **kw}))


def study_cfg() -> dict:
    w = game.cfg().get("warden", {})
    s = w.get("study", {})
    return {"enabled": w.get("enabled", True), "scope": s.get("scope", "universe"),
            "batch": int(s.get("tickers_per_session", 8)), "max_sessions": int(s.get("max_sessions_per_night", 10)),
            "stop_before_open_min": int(s.get("stop_before_open_min", 60))}


# ---------------- the market clock ----------------

def _hours(rh, day: str) -> dict:
    return rh.get_market_hours("XNYS", day) or {}


def _ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def market_clock(now: datetime | None = None) -> dict:
    """{"open_now": bool, "next_day": "YYYY-MM-DD", "next_open": datetime} from Robinhood's NYSE calendar."""
    import rh_individual.broker as broker
    broker.login()
    rh = broker.rh
    now = now or datetime.now(timezone.utc)
    today = now.astimezone().date()
    h = _hours(rh, today.isoformat())
    o, c = _ts(h.get("opens_at")), _ts(h.get("closes_at"))
    open_now = bool(h.get("is_open") and o and c and o - timedelta(minutes=60) <= now <= c + timedelta(minutes=20))
    if h.get("is_open") and o and now < o - timedelta(minutes=60):
        return {"open_now": False, "next_day": today.isoformat(), "next_open": o}
    for k in range(1, 12):
        d = (today + timedelta(days=k)).isoformat()
        hh = _hours(rh, d)
        if hh.get("is_open"):
            return {"open_now": open_now, "next_day": d, "next_open": _ts(hh.get("opens_at"))}
    return {"open_now": open_now, "next_day": (today + timedelta(days=1)).isoformat(), "next_open": None}


# ---------------- tickers ----------------

def symbols(scope: str) -> list:
    c = game.cfg()
    held = {p["symbol"] for p in (game.sync()["sheet"].get("account") or {}).get("positions", [])}
    # tradable tickers, plus newly added ones still waiting for the user's review (research only; nothing trades
    # them until they are switched on). Tickers the user switched off themselves stay out.
    uni = {t for t, a in c.get("assets", {}).items()
           if not a.get("unknown") and (a.get("enabled", True) or a.get("added_by"))}
    return sorted(held if scope == "held" else uni if scope == "universe" else held | uni)


# ---------------- the owl's session ----------------

def owl_prompt(day: str, batch: list) -> str:
    return f"""{PERSONA}

Tonight you create new indicator combinations for the Fox, one per ticker, for trading day {day}, and name
each one as an enchanted item (from what the ticker is and what the strategy does) and explain it. You are his advisor: he decides which to crown and trades. Your only tool is the workshop:
`.venv/bin/python -m dreadfox.workshop <command>` (run it with Bash; nothing else is allowed).

Tickers for this session: {', '.join(batch)}

1. Run `.venv/bin/python -m dreadfox.workshop briefing` once: champions, timeframes with enough history,
   and which indicator-family combinations won on earlier nights. Build on what worked.
2. For each ticker:
   a. optionally `workshop chart SYM` to read its trend, momentum and volatility across timeframes;
   b. pick 2-4 indicator families that suit that chart (trend tickers: ma/adx/supertrend/donchian/macd;
      ranging or mean-reverting: rsi/bollinger/stochastic/cci/williams; volume tells: obv/cmf/mfi/volume/rel_volume;
      the finer families from the old Indicator Forge: ichimoku (70 ways of reading the cloud: retests, twists,
      stretch from the kijun, stack weakening...), ttm (squeeze fired / trend), heikin_ashi (runs, flips, strong
      candles), ribbon (3 averages agreeing), compound (several indicators in one rule)) and a
      timeframe it has history for; add a coarser --filter timeframe when a higher-timeframe trend should agree;
      `workshop evolve SYM fam1,fam2[,fam3] --tf <tf> [--filter 1d] [--style uptrend_swing|multi_tf]`. The engine breeds
      hundreds of variants and returns the fittest. --style uptrend_swing breeds a "buy the dips, sell the spikes,
      only while the long-term uptrend holds" strategy: give it one trend family (ma, adx, supertrend, ichimoku,
      macd) and one or two oscillator families (rsi, bollinger, stochastic, williams, cci, mfi, vwap), and a
      coarser --filter timeframe for the trend. Use it on tickers in a long-term uptrend with choppy intraday or
      daily swings. --style multi_tf breeds a council of 2-3 timeframes working together (the trading bars and
      coarser ones; with no --filter it adds a middle timeframe and the daily): each timeframe gets its own rules
      (1-3, any block the families allow: comparisons, trends, named setups, price action) and the strategy buys
      when the timeframes agree (all of them, or any 2 of 3: it breeds both). E.g. a daily trend, an hourly
      momentum turn and a 30-minute oversold trigger in one strategy. Pin which families each timeframe uses with
      fam@tf (e.g. `workshop evolve SYM ma@1d,macd@1h,rsi@30m`; at most 3 timeframes; it trades the finest).
      Try it where a ticker's timeframes tell different stories in `workshop chart SYM`. Intraday strategies are
      always bred twice, with regular-hours and with 24h indicators (pre-market, after-hours, overnight); the better
      on the same window is kept and the output shows both.
      You may try up to 3 times with other families, styles or timeframes; the best try is kept;
   c. name it as an ENCHANTED ITEM and explain it to the Fox: `workshop submit SYM "<Name>" "<explanation>"`.
      Its KIND is fixed by what the ticker is (shown in the briefing and `workshop chart SYM`): a company's stock
      is an Item (a weapon or tool), a dividend stock a Charm, a leveraged ETF a Spell, an inverse ETF a Hex, a
      crypto ETF an Arcane rune, a commodity ETF an Elixir, an income ETF a Chalice, a foreign ADR a Foreign relic,
      and so on. Name it within that kind, from **what the ticker is** (the company, its trade, the metal, the
      index, the direction) **and what the strategy does** (dip buyer, breakout rider, spike seller, volume
      tracker...). Examples: SQQQ (3x inverse Nasdaq-100) with a volume-burst entry → "Hex of the Falling Nasdaq
      Storm"; MU (memory chips) riding hourly trend surges → "Siliconforged Surge Blade"; SLV (silver bullion)
      buying oversold dips → "Moonsilver Elixir of the Low Tide"; JEPI (covered-call income) → "Chalice of the
      Patient Premium". Every name unique.
      The explanation must describe the winner's rules EXACTLY as the evolve output lists them (read the "Winner:"
      line: which way each comparison points, e.g. `obv > obv_ema` means OBV above its average, not below).
      The explanation (1-2 sentences, plain words): what it does, when it fires and exits, why it might suit this
      ticker, and any warning (few trades, short history, a fit that looks too good). The Fox decides what goes
      crown: a strategy can take over a ticker only with enough backtest evidence (at least 10 trades, 3 out-of-sample
      on daily bars; fewer on short charts: 5 trades on 1m-10m, 7 on 30m, 8 on 1h, 2 out-of-sample;
      warden.study.min_trades_by_tf), positive out-of-sample, clearly better than the champion), so prefer
      strategies that trade often enough.
3. Every ticker in this session must be submitted before you finish. Be brief: no commentary between tool calls.
   When all are submitted, reply with one line: done."""


def run_owl(day: str, batch: list, log) -> str:
    env, args, _ = brain.resolve("warden")
    provider = brain.choice("warden")[0]["provider"]
    env = {**brain.bridged(env, provider), "DREADFOX_WORKSHOP_SOURCE": "owl"}
    prompt = owl_prompt(day, batch)
    try:                                                # every workshop command the owl may run
        from dreadfox import toolbox
        prompt += toolbox.md("owl", local=provider != "claude")
    except Exception as e:
        log(f"tool catalog unavailable: {e}")
    cmd = ["claude", "-p", "--output-format", "text", "--tools", "Bash",
           "--allowedTools", "Bash(.venv/bin/python -m dreadfox.workshop:*)", "--strict-mcp-config", *args]
    try:
        p = subprocess.run(cmd, env=brain.child_env(env), capture_output=True, text=True, timeout=45 * 60, cwd=ROOT,
                           input=prompt)         # on stdin: an argument is capped at 128 KB
        log(f"owl session ({len(batch)} tickers) exit {p.returncode}: {(p.stdout or p.stderr).strip()[-400:]}")
        return p.stdout
    except subprocess.TimeoutExpired:
        log("owl session timed out")
        return ""


def auto_hunt(day: str, sym: str, log) -> bool:
    """The owl left a ticker undone: evolve it with the best-known families and name it by rule."""
    data = backtest.data_for(sym)
    ok = workshop.usable_tfs(data)
    if not ok:
        log(f"{sym}: no usable history; skipped")
        return False
    best = {}
    for p in workshop.history(None, 100):
        if p.get("tf") in ok:
            k = (tuple(sorted(p.get("families", []))), p["tf"])
            best[k] = max(best.get(k, -1e9), p.get("margin") or 0)
    fams, tf = (list(max(best, key=best.get)[0]), max(best, key=best.get)[1]) if best else (["rsi", "ma", "bollinger"], "1d")
    workshop.CURRENT.write_text(json.dumps({"day": day, "tickers": [sym]}))
    os.environ["DREADFOX_WORKSHOP_SOURCE"] = "auto"
    try:
        workshop.do_evolve(sym, fams, tf, ["1d"] if tf != "1d" and "1d" in ok else [])
        return _auto_name(day, sym, fams, tf)
    finally:
        os.environ.pop("DREADFOX_WORKSHOP_SOURCE", None)


def _auto_name(day: str, sym: str, fams: list, tf: str) -> bool:
    """The owl left a ticker undone: name its enchanted item by rule (kind + the ticker's own name)."""
    from dreadfox import kinds
    h = workshop.hunt(day, sym)
    if not h.get("best"):
        return False
    k = kinds.kind_for(sym)
    nm = (kinds.names().get(sym) or {}).get("name") or sym
    title = f"{kinds.name_of(k)} of {nm.split(' ')[0]} ({fams[0].upper()}, {tf})"[:60]
    workshop.submit(sym, title, f"Bred by rule from {'+'.join(fams)} on {tf} bars while the owl was elsewhere: "
                                f"{h['best'].get('rules')}")
    return True


# ---------------- notes for the Fox ----------------

def note_line(b: dict) -> str:
    """A blueprint for the Fox's notes: the real rules first (they trade), then the owl's words and the evidence."""
    from dreadfox import kinds
    f = ((b.get("stats") or {}).get("strategy") or {}).get("full") or {}
    return (f"“{b.get('title', '?')}” ({kinds.name_of(b.get('kind'))}, {b['id']}). Rules: {b.get('rules')}. "
            f"Evidence: {b.get('trades', '?')} trades ({b.get('oos_trades', '?')} out-of-sample), return "
            f"{f.get('total_return_pct', '?')}% vs buy & hold {f.get('buy_hold_pct', '?')}%, max drawdown "
            f"{f.get('max_drawdown_pct', '?')}%, score {b.get('score')} vs champion {b.get('champion_score')}"
            f"{' (beats it)' if b.get('beats') else ''}."
            + (f" Also works on: {', '.join(x['symbol'] for x in b['fits'][:6])}." if b.get("fits") else "")
            + f" The owl: {b.get('comment', '')}")


def write_notes(day: str, syms: list, use_model: bool, log) -> dict:
    lines, tick = [], {}
    for b in workshop.blueprints():
        if b["day"] != day or b["symbol"] not in syms:
            continue
        tick[b["symbol"]] = note_line(b)
        lines.append(f"{b['symbol']}: {tick[b['symbol']]}")
    notes = {"for_day": day, "date": datetime.now().date().isoformat(), "summary": "", "tickers": tick,
             "model": brain.describe("warden")}
    if use_model and lines:
        try:
            notes["summary"] = brain.ask("warden", f"""{PERSONA}

Tonight's hunt for {day} is done. In 2-3 sentences, in your voice (no stage directions), tell the Fox which of
your named strategies look strongest against his champions, any pattern across tickers, and what he should be
wary of (thin trade counts, short histories, fits that look too good). He decides which to crown.

{chr(10).join(lines[:80])}

Reply with plain prose only.""")[:700]
            if any(x in notes["summary"] for x in ("<invoke", "system-reminder", "```", "</", "EOF")):
                log("summary rejected (not plain prose)")
                notes["summary"] = ""
        except Exception as e:
            log(f"summary: {e}")
    if not notes["summary"]:
        beat = sum(1 for b in workshop.blueprints() if b["day"] == day and b.get("beats"))
        notes["summary"] = f"{len(tick)} blueprints for {day}; {beat} beat their ticker's champion in backtests."
    gadgets.NOTES.parent.mkdir(parents=True, exist_ok=True)
    gadgets.NOTES.write_text(json.dumps(notes, indent=1))
    return notes


FORGE_STATUS = game.STATE / "forge_status.json"
FORGE_TRIES = 3                                        # forge starts per trading day after failures / waits


def forge_running() -> bool:
    try:
        st = json.loads(FORGE_STATUS.read_text())
    except (OSError, ValueError):
        return False
    if st.get("state") != "running":
        return False
    try:                                                # a crashed run must not block forever
        return (datetime.now(timezone.utc) - _ts(st["ts"])) < timedelta(minutes=50)
    except (KeyError, TypeError, ValueError):
        return False


def launch_forge(why: str, log=lambda m: None) -> bool:
    """Start the Fox's forge session now (detached, through systemd so it survives the caller)."""
    if forge_running():
        log("forge: already running")
        return False
    unit = f"dreadfox-forge-{datetime.now():%Y%m%d-%H%M%S}"
    cmd = ["systemd-run", "--user", "--collect", f"--unit={unit}", f"--working-directory={ROOT}",
           "--property=TimeoutStartSec=50min", str(ROOT / "dreadfox" / "run_fox.sh"), "forge"]
    try:
        subprocess.run(cmd, check=True, capture_output=True, env=brain.child_env(), stdin=subprocess.DEVNULL)
    except Exception as e:
        log(f"forge: could not start via systemd-run ({e}); starting directly")
        subprocess.Popen([str(ROOT / "dreadfox" / "run_fox.sh"), "forge"], cwd=ROOT, env=brain.child_env(),
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    FORGE_STATUS.write_text(json.dumps({"state": "running", "why": why, "ts": datetime.now(timezone.utc).isoformat(
        timespec="seconds")}))
    workshop.log_event("forge", "", f"the Fox's forge started ({why})", by="hunt")
    log(f"forge started: {why}")
    return True


def start_forge(day: str, log) -> bool:
    """Once the owl's line-up for `day` is complete, the Fox's forge runs; again whenever a later hunt added
    strategies since the last forge (e.g. a new ticker, a re-hunt), so every new strategy meets the crowning rule."""
    marker = workshop.DIR / day / "_forge_started"
    n_now = sum(1 for b in workshop.blueprints() if b["day"] == day)
    try:
        prev = json.loads(marker.read_text())
        n_then, tries = int(prev.get("blueprints", 0)), int(prev.get("tries", 1))
    except (OSError, ValueError, AttributeError):
        n_then, tries = (0 if not marker.exists() else n_now), 1   # an old-style marker: count as up to date
    try:
        last = json.loads(FORGE_STATUS.read_text()).get("state")
    except (OSError, ValueError, AttributeError):
        last = None
    # the last forge failed (e.g. timed out) or waited for Claude: start it again, a few times per day at most
    retry = marker.exists() and n_now <= n_then and last in ("failed", "waiting") and tries < FORGE_TRIES
    if marker.exists() and n_now <= n_then and not retry:
        return False
    if brain.forge_waits_for_claude():                  # Claude unavailable: the forge waits for it (next hour)
        log("forge: waiting for Claude (unavailable)")
        return False
    new = n_now - n_then if marker.exists() else n_now
    why = (f"the owl's line-up for {day} is complete" if not marker.exists()
           else f"the last forge {'waited for Claude' if last == 'waiting' else 'failed'}; trying again "
                f"({tries + 1}/{FORGE_TRIES})" if retry
           else f"the owl added {new} new strateg{'y' if new == 1 else 'ies'} for {day}")
    if not launch_forge(why, log):
        return False
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"ts": datetime.now().isoformat(), "blueprints": n_now,
                                  "tries": tries + 1 if retry else 1}))
    from dreadfox import chat
    chat.append("system", f"🦊 {why[0].upper() + why[1:]}: the Fox's forge is crowning the most effective strategy "
                          "per ticker (see the Enchanted Items page).", note=True)
    return True


def forge_proposals(log=lambda m: None) -> bool:
    """The Warden's chat proposals (`workshop propose`) go to the Fox's forge at once, not at the next hunt: start a
    forge when a chat blueprint for the current line-up arrived after the last forge started. Not during a hunt (its
    own forge follows) nor while a forge runs (the watcher asks again every few minutes, so none is missed)."""
    day = workshop.current()["day"]
    try:
        if json.loads(STATUS.read_text()).get("state") == "hunting":
            return False
    except (OSError, ValueError, AttributeError):
        pass
    if forge_running():
        return False
    marker = workshop.DIR / day / "_forge_started"
    since = marker.stat().st_mtime if marker.exists() else 0.0
    new = [b for b in workshop.blueprints() if b["day"] == day and b.get("by") == "warden-chat"
           and b.get("status") == "new" and _ts(b.get("ts") or "1970-01-01T00:00:00+00:00").timestamp() > since]
    if not new:
        return False
    if brain.forge_waits_for_claude():
        log("forge: the Warden's proposal waits for Claude (unavailable)")
        return False
    names = ", ".join(f"{b.get('title') or b['id']} ({b['symbol']})" for b in new[:3]) + (" and more" if len(new) > 3 else "")
    why = f"the Warden proposed {names} from a chat with the user"
    if not launch_forge(why, log):
        return False
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"ts": datetime.now().isoformat(), "tries": 1,
                                  "blueprints": sum(1 for b in workshop.blueprints() if b["day"] == day)}))
    from dreadfox import chat
    chat.append("system", f"🦊 {why[0].upper() + why[1:]}: the Fox's forge is testing it against the champion and "
                          "crowns it if the evidence clears the bar (see the Enchanted Items page).", note=True)
    return True


# ---------------- the hunt ----------------

def pending(tickers: list | None = None) -> dict:
    """What a plain hunt (no --redo) would do now, without starting one: the trading day it hunts for, the
    tickers still missing a strategy, and those deferred (no usable history yet). For the Hunt buttons."""
    day = market_clock()["next_day"]
    syms = [s.upper() for s in tickers] if tickers else symbols(study_cfg()["scope"])
    done = workshop.delivered(day)
    try:
        deferred = set(json.loads((workshop.DIR / day / "_deferred").read_text()))
    except (OSError, ValueError, TypeError):
        deferred = set()
    todo = [s for s in syms if s not in done and s not in deferred]
    return {"day": day, "total": len(syms), "done": len([s for s in syms if s in done]), "todo": todo,
            "deferred": sorted(deferred & set(syms))}



def hunt(force: bool = False, tickers: list | None = None, use_model: bool = True, forge: bool = True,
         redo: bool = False) -> dict:
    """force: run even while the market is open / near the open. redo: hunt the tickers again even if they
    already have a blueprint for the next trading day (a fresh blueprint each)."""
    sc = study_cfg()
    DIR.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    lock = open(DIR / "study.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return {"skipped": "a hunt is already running"}
    logf = LOGS / f"warden-{datetime.now():%F}.log"

    def log(m):
        with logf.open("a") as f:
            f.write(f"{datetime.now():%T} {m}\n")
    try:
        clock = market_clock()
        if clock["open_now"] and not force:
            return {"skipped": "market open"}
        day = clock["next_day"]
        syms = [s.upper() for s in tickers] if tickers else symbols(sc["scope"])
        if redo:                                        # start these tickers over: archive tonight's hunt files
            old = workshop.DIR / day / "_redo" / datetime.now().strftime("%H%M%S")
            for x in syms:
                f = workshop.hunt_file(day, x)
                if f.exists():
                    old.mkdir(parents=True, exist_ok=True)
                    f.replace(old / f.name)
            workshop.log_event("start", "", f"manual re-hunt of {len(syms)} ticker(s) for {day}", by="hunt")
        todo = [s for s in syms if s not in workshop.delivered(day)]
        deferred_f = workshop.DIR / day / "_deferred"           # no .json: delivered() reads *.json as hunts
        try:
            deferred = set(json.loads(deferred_f.read_text()))
        except (OSError, ValueError, TypeError):
            deferred = set()
        if not redo:                                    # no usable history tonight: out of the quota until the next day
            todo = [s for s in todo if s not in deferred]

        def quota_met():
            log(f"nothing to hunt: every ticker already has a strategy for {day}"
                + (f" ({len(deferred)} deferred: no usable history yet)" if deferred else "")
                + "; re-hunt them to breed fresh ones")
            _status("idle", f"quota met for {day}" + (f" ({len(deferred)} deferred: no usable history yet)"
                                                      if deferred else ""), day=day)
            if use_model and forge:
                start_forge(day, log)
            return {"skipped": f"quota met for {day}", "deferred": sorted(deferred)}
        if not todo:
            return quota_met()
        deadline = (clock["next_open"] - timedelta(minutes=sc["stop_before_open_min"])) if clock["next_open"] else None
        _status("hunting", "saving today's bars", day=day, todo=len(todo), total=len(syms))
        log(f"hunt for {day}: {len(todo)}/{len(syms)} tickers to do")
        workshop.log_event("start", "", f"hunt for {day}: {len(todo)} of {len(syms)} tickers to do", by="hunt")
        lc = bars.DIR / "last_collect.json"
        try:
            age = datetime.now(timezone.utc) - _ts(json.loads(lc.read_text())["ts"])
        except (OSError, ValueError, KeyError, TypeError):
            age = timedelta(days=9)
        if age > timedelta(hours=6) or force:
            log(f"archive: {bars.collect(syms)}")
        else:                                           # a ticker added since the last collect has no bars yet
            missing = [s for s in todo if not bars.load(s, "1d")]
            if missing:
                log(f"archive (new tickers): {bars.collect(missing, mark=False)}")
        # A ticker without enough history on any timeframe (e.g. a new listing the scanner just added) can't be
        # evolved: the owl and the automatic evolution both give up. Defer it for tonight instead of spending an
        # owl session on it every hour; the next trading day's hunt checks it again.
        no_hist = [s for s in todo if not workshop.usable_tfs(backtest.data_for(s))]
        if no_hist:
            deferred |= set(no_hist)
            deferred_f.parent.mkdir(parents=True, exist_ok=True)
            deferred_f.write_text(json.dumps(sorted(deferred)))
            todo = [s for s in todo if s not in deferred]
            log(f"deferred (no usable history yet): {', '.join(no_hist)}")
            workshop.log_event("deferred", "", f"no usable history yet: {', '.join(no_hist)}", by="hunt")
            if not todo:
                return quota_met()
        marker = workshop.DIR / day / "_nightly_done"
        if not marker.exists():
            try:
                from dreadfox import raid
                raid.judge_vetoes()
            except Exception as e:
                log(f"judge_vetoes: {e}")
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(datetime.now().isoformat())
        sessions = 0
        while todo and sessions < sc["max_sessions"]:
            if deadline and datetime.now(timezone.utc) > deadline and not force:
                log("stopped: the market opens soon")
                break
            batch = todo[:sc["batch"]]
            workshop.CURRENT.write_text(json.dumps({"day": day, "tickers": batch}))
            _status("hunting", f"the owl is breeding strategies for {', '.join(batch)}", day=day,
                    done=len(syms) - len(todo), total=len(syms))
            workshop.log_event("session", "", f"owl session {sessions + 1}: {', '.join(batch)}", by="hunt")
            if use_model:
                run_owl(day, batch, log)
                sessions += 1
            done = workshop.delivered(day)
            for s in [x for x in batch if x not in done]:
                _status("hunting", f"automatic evolution for {s}", day=day, done=len(done), total=len(syms))
                try:
                    auto_hunt(day, s, log)
                except Exception as e:
                    log(f"{s}: auto hunt failed: {e}")
            todo = [s for s in todo if s not in workshop.delivered(day) and s not in batch]
        _status("hunting", "cross-checking each strategy on the other tickers", day=day)
        try:
            log(f"cross-check: {workshop.cross_check_blueprints(day, log)} blueprints, "
                f"{gadgets.refresh_fits(log)} proven items")
            gadgets.retest_all(force=True, log=log)          # every item on its tickers, on the latest bars
        except Exception as e:
            log(f"cross-check failed: {e}")
        _status("hunting", "writing notes for the Fox", day=day)
        notes = write_notes(day, syms, use_model, log)
        done = workshop.delivered(day)
        from dreadfox import chat
        chat.append("warden", f"🦉 Hunt for {day}: {notes['summary']}", note=True)
        left = [s for s in syms if s not in done]
        workshop.log_event("done", "", f"{len(done)}/{len(syms)} tickers have a blueprint for {day}", by="hunt")
        if forge:                                       # every hunt that added strategies ends in a forge
            start_forge(day, log)
        _status("idle", f"{len(done)}/{len(syms)} tickers have a blueprint for {day}"
                + (f"; {len(left)} left for the next run" if left else ""), day=day, done=len(done), total=len(syms))
        return {"day": day, "done": len(done), "total": len(syms), "left": left, "sessions": sessions}
    except Exception as e:
        log(traceback.format_exc()[-1500:])
        _status("failed", f"{type(e).__name__}: {e}")
        raise
    finally:
        lock.close()


def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--force", action="store_true", help="run even while the market is open / the Warden is off")
    p.add_argument("--tickers")
    p.add_argument("--no-model", action="store_true", help="automatic evolutions only (no tokens)")
    p.add_argument("--no-forge", action="store_true", help="don't start the Fox's forge afterwards")
    p.add_argument("--redo", action="store_true", help="hunt the tickers again even if they already have a blueprint")
    p.add_argument("--then-forge", action="store_true", help="start the Fox's forge when this hunt is done")
    p.add_argument("--forge-now", action="store_true", help="only start the Fox's forge now (no hunt)")
    a = p.parse_args(argv)
    if a.forge_now:
        ok = launch_forge("started by hand")
        print("forge started" if ok else "a forge is already running")
        return 0
    if not study_cfg()["enabled"] and not a.force:
        print("the Warden is switched off (warden.enabled)")
        return 0
    res = hunt(a.force, a.tickers.split(",") if a.tickers else None, use_model=not a.no_model,
               forge=not a.no_forge, redo=a.redo)
    if a.then_forge and not res.get("skipped", "").startswith("a hunt"):
        launch_forge("started by hand after a manual hunt")
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
