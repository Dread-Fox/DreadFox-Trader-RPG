"""Dread Fox watcher: cheap polling (no AI) that wakes the Fox on hard triggers.

Triggers (settings in config.json -> "triggers"):
  move      held/unlocked ticker moves ±3% from previous close, then every further ±2%
  pnl       a position's unrealized gain/loss crosses ±5% / ±10%
  near_stop price within 1% of an open raid's stop
  goal      an open raid reached the +goal (switch to trailing now)
  vanished  a raid's shares are gone (stop filled / sold): reconcile
  news      new headline on a held ticker (or an open raid)
  scalp     a Quick Strike is ready (VWAP pullback in a top uptrend sector); with the Quick Strike
            Autopilot spell (scalping.autopilot) it is placed at once instead of waking the Fox. After eod_cancel_et unfilled
            Quick Strike targets are cancelled and the shares kept as holdings.
  windfall  rising prices opened room under the exposure ceiling (wards.py)
  Also: Brink Ward margin guard + daily loss limit (wards.py) and the Twilight Exit (twilight.py).
  spell     an action or script spell the Fox cast on the user's command says to wake him (spell_rules.py,
            spell_scripts.py); the watcher also runs every action spell and every due script spell on each poll
  scan      the sector scanner (every scanner.intraday.every_min in regular hours) found a strong new
            setup (score >= min_score) in a sector the War Council funds
Also runs the Oath of the Iron Purse ratchet (dreadfox/ratchet.py) on every poll.
Rate limits: min gap between event runs, per-trigger cooldown, daily cap, one run at a time.

Run as a service: .venv/bin/python -m dreadfox.watcher
"""
import json
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from dreadfox import game, raid, ratchet

ET = ZoneInfo("America/New_York")
HERE = Path(__file__).resolve().parent
STATE_FILE = game.STATE / "watcher.json"
TRIG_DIR = game.STATE / "triggers"
RUNNER = HERE / "run_fox.sh"


def _band(pct: float, base: float, step: float) -> int:
    """0 inside ±base; ±1 at base, ±2 at base+step, ..."""
    a = abs(pct)
    if a < base:
        return 0
    n = int((a - base) // step) + 1
    return n if pct > 0 else -n


def _mark(pct: float, marks: list) -> float:
    hit = [m for m in sorted(marks) if abs(pct) >= m]
    return (hit[-1] if pct > 0 else -hit[-1]) if hit else 0.0


def _news_triggers(t: dict, watch: set) -> dict:
    """The news that may wake the Fox: nothing unless triggers.news_wakes_fox is on. The sweep is taken either way,
    so switching it on later does not wake him for old headlines."""
    fresh = _news_for(watch)
    return fresh if t.get("news_wakes_fox", False) else {}


def evaluate(st: dict, cfg: dict, quotes: dict, positions: dict, raids: list, news: dict) -> list:
    """Pure trigger logic. Mutates st (per-day memory of what already fired). Returns new triggers.
    quotes: {sym: {"price", "prev_close"}}; positions: {sym: {"qty", "avg_cost"}}
    raids: open raids from the journal; news: {sym: [{"id", "title", "published_at"}]}"""
    t = cfg["triggers"]
    s = cfg["strategy"]
    oath = cfg.get("iron_purse", {}).get("enabled", False)
    out = []
    bands, marks, once = st.setdefault("bands", {}), st.setdefault("marks", {}), st.setdefault("once", {})
    seen = st.setdefault("news_seen", {})

    for sym, q in quotes.items():
        if not q.get("prev_close"):
            continue
        pct = (q["price"] / q["prev_close"] - 1) * 100
        b = _band(pct, t["move_from_prev_close_pct"], t["move_step_pct"])
        old = bands.get(sym, 0)
        if b != 0 and (abs(b) > abs(old) or (b > 0) != (old > 0)):
            out.append({"kind": "move", "symbol": sym, "detail": f"{pct:+.2f}% vs previous close ({q['price']})"})
        bands[sym] = b if abs(b) >= abs(old) or (b > 0) != (old > 0) else old

    for sym, p in positions.items():
        q = quotes.get(sym)
        if not q or not p.get("avg_cost"):
            continue
        pnl = (q["price"] / p["avg_cost"] - 1) * 100
        m = _mark(pnl, t["position_pnl_marks_pct"])
        old = marks.get(sym, 0.0)
        if m != 0 and (abs(m) > abs(old) or (m > 0) != (old > 0)):
            out.append({"kind": "pnl", "symbol": sym, "detail": f"position {pnl:+.2f}% vs cost {p['avg_cost']}"})
            marks[sym] = m

    for r in raids:
        sym, tid = r["symbol"], r["trade_id"]
        held = positions.get(sym, {}).get("qty", 0)
        if held < float(r["qty"]) and not once.get(f"vanished:{tid}"):
            out.append({"kind": "vanished", "symbol": sym, "trade_id": tid,
                        "detail": f"account holds {held} < raid qty {r['qty']}"})
            once[f"vanished:{tid}"] = True
            continue
        q = quotes.get(sym)
        if not q:
            continue
        if not oath and not r.get("trailing") and q["price"] >= r["entry"] * (1 + s["trail_trigger_pct"] / 100) \
                and not once.get(f"goal:{tid}"):
            out.append({"kind": "goal", "symbol": sym, "trade_id": tid,
                        "detail": f"price {q['price']} reached +{s['trail_trigger_pct']}% goal"})
            once[f"goal:{tid}"] = True
        if r.get("stop") and not r.get("trailing") and q["price"] <= r["stop"] * (1 + t["near_stop_pct"] / 100) \
                and not once.get(f"near:{tid}"):
            out.append({"kind": "near_stop", "symbol": sym, "trade_id": tid,
                        "detail": f"price {q['price']} within {t['near_stop_pct']}% of stop {r['stop']}"})
            once[f"near:{tid}"] = True

    for sym, items in news.items():
        known = set(seen.get(sym, []))
        first_look = sym not in seen
        fresh = [n for n in items if n["id"] not in known]
        seen[sym] = list(known | {n["id"] for n in items})[-200:]
        if fresh and not first_look:            # the first poll only learns what already exists
            out.append({"kind": "news", "symbol": sym,
                        "detail": f"{len(fresh)} new item(s)",
                        "headlines": [n["title"][:200] for n in fresh[:5]]})
    return out


def rh_status(status: str, detail: str = "") -> None:
    """Robinhood connection status for the app's sidebar light and Reconnect button."""
    (game.STATE / "rh_status.json").write_text(json.dumps(
        {"status": status, "detail": detail[:200], "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
         "by": "watcher"}))


def scan_triggers(st: dict, cfg: dict, rh, quotes: dict) -> list:
    """Intraday sector scan: wake the Fox for strong new setups in funded sectors (once per symbol+setup a day)."""
    sc = cfg.get("scanner", {})
    it = sc.get("intraday", {})
    if not (sc.get("enabled") and it.get("wake_fox")) or not ratchet.market_open():
        return []
    last = st.get("last_scan")
    if last and time.time() - last < it.get("every_min", 15) * 60:
        return []
    st["last_scan"] = time.time()
    from dreadfox import scanner, signals as sg
    board = scanner.scan(rh, live={s: q["price"] for s, q in quotes.items()})
    tilts = {}
    weights = sg.council_from_scanner(board["sectors"], tilts, sc.get("reversal", {}).get("min_weight", 0.10))
    seen = st.setdefault("scan_seen", [])
    out = []
    for x in board["setups"]:
        key = f"{x['symbol']}:{x['type']}"
        if x["score"] < it.get("min_score", 70) or key in seen or weights.get(x["sector"], {}).get("weight", 0) <= 0:
            continue
        seen.append(key)
        out.append({"kind": "scan", "symbol": x["symbol"],
                    "detail": f"{x['type']} (score {x['score']}) in {x['sector']} "
                              f"[{board['sectors'][x['sector']]['state']}]: {x['reason']}"})
    return out[:3]                                       # at most three new setups per scan


def scalp_triggers(st: dict, cfg: dict, rh, broker, quotes: dict, positions: dict) -> list:
    """Quick Strikes: find ready VWAP pullbacks; wake the Fox, or place them directly (executor=watcher)."""
    sc = cfg.get("scalping", {})
    if not ratchet.market_open():
        return []
    from dreadfox import scalps, scanner
    scalps.eod_release(broker, log=lambda m: print(f"watcher: {m}", flush=True))   # open targets: always released
    if not sc.get("enabled"):                     # the Quick Strikes skill is off: no scans
        return []
    last = st.get("last_scalp_scan")
    if last and time.time() - last < sc.get("every_min", 5) * 60:
        return []
    st["last_scalp_scan"] = time.time()
    res = scalps.scan(scanner.load(max_age_min=20, rh=rh), rh, {s: q["price"] for s, q in quotes.items()},
                      held=set(positions))
    seen = st.setdefault("scalp_seen", [])
    ready = [s for s, x in res["candidates"].items() if x.get("ready") and s not in seen]
    if not ready:
        return []
    if not sc.get("autopilot", sc.get("executor") == "watcher"):     # Quick Strike Autopilot spell off
        seen += ready
        return [{"kind": "scalp", "symbol": s, "detail": f"Quick Strike ready: VWAP pullback, hit rate "
                 f"{res['candidates'][s]['hit_rate']} over {res['candidates'][s]['touches']} past pullbacks"}
                for s in ready[:2]]
    out = raid.plan("event")                      # autopilot: size and place by the rules
    for row in out.get("quick_strikes", []):
        if row.get("action") != "quick_strike" or row["symbol"] not in ready:
            continue
        seen.append(row["symbol"])
        try:
            r = broker.scalp(row["symbol"], row["qty"], row["target_pct"], "watcher: VWAP pullback")
            if r.get("sell_order_id"):
                raid.record_scalp(row["symbol"], row["qty"], r["fill"], r["sell_order_id"], r["target"])
                from dreadfox import chat
                chat.append("fox", f"Quick Strike: bought {row['qty']} {row['symbol']} at {r['fill']}, "
                                   f"target {r['target']}.", note=True)
        except Exception as e:
            print(f"watcher: Quick Strike {row['symbol']} not placed: {e}", flush=True)
            if "day trade" in str(e).lower():
                from dreadfox import chat
                chat.append("fox", f"Robinhood refused a day trade ({e}); I stop Quick Strikes for today.", note=True)
                st["scalp_seen"] = list(res["candidates"])
    return []


def allowed(st: dict, cfg: dict, trig: dict, now: datetime) -> bool:
    t = cfg["triggers"]
    if st.get("runs_today", 0) >= t["max_event_runs_per_day"]:
        return False
    last = st.get("last_run")
    if last and now - datetime.fromisoformat(last) < timedelta(minutes=t["min_minutes_between_event_runs"]):
        return False
    key = f"{trig['kind']}:{trig['symbol']}"
    cd = st.setdefault("cooldown", {}).get(key)
    if cd and now - datetime.fromisoformat(cd) < timedelta(minutes=t["cooldown_minutes_per_trigger"]):
        return False
    return True


# ---------------- live loop (robin_stocks for cheap polling) ----------------

def _overnight_items(broker):
    """Outside the watcher's active hours: run the enchanted items through the overnight 24 Hour Market
    (gadgets.live.trade_hours = 24h; gadget_exec trades only the tickers that have it and reads their live
    overnight prices itself)."""
    from dreadfox import gadget_exec, gadgets, recipes
    try:
        if gadgets.cfg()["trade_hours"] != "24h" or recipes.phase_of(datetime.now(timezone.utc)) != "overnight":
            return
        if not gadgets.deployed() and not any(v.get("trade") for v in gadget_exec._load().values()):
            return
        broker.login()
        rh = broker.rh
        from rh_individual.local_settings import get as local
        positions = {}
        for p in rh.get_open_stock_positions(account_number=local("trading_account")) or []:
            q = float(p["quantity"])
            if q > 0:
                positions[rh.get_symbol_by_url(p["instrument"])] = {"qty": q,
                                                                     "avg_cost": float(p.get("average_buy_price") or 0)}
        gadget_exec.tick(broker, positions, {}, log=lambda m: print(f"watcher: {m}", flush=True))
    except Exception as e:
        print(f"watcher: overnight enchanted-item error {type(e).__name__}: {e}", flush=True)


def _fetch(rh, symbols):
    quotes = {}
    for q in rh.get_quotes(symbols) or []:
        if not q:
            continue
        px = q.get("last_extended_hours_trade_price") or q.get("last_trade_price")
        reg = q.get("last_trade_price")
        quotes[q["symbol"]] = {"price": float(px or reg), "prev_close": float(q.get("adjusted_previous_close") or 0)}
    return quotes


_NEWS = {"result": None, "lock": threading.Lock()}


def _news_desk(broker):
    """The news desk, around the clock and weekends included (not only in the active hours): every
    triggers.poll_news_sec it sweeps the whole universe into the news store (dreadfox/news.py), which every Fox loop
    and the Scanner page read. The main loop takes the latest sweep for its news triggers."""
    from dreadfox import news
    while True:
        wait = 300
        try:
            wait = int(game.cfg()["triggers"].get("poll_news_sec", 300))
            broker.login()
            r = news.sweep(broker.rh, log=lambda m: print(f"watcher: {m}", flush=True))
            with _NEWS["lock"]:
                _NEWS["result"] = r
        except Exception as e:
            print(f"watcher: news sweep failed {type(e).__name__}: {e}", flush=True)
            wait = min(wait, 120)
        time.sleep(max(60, wait))


def _news_for(symbols) -> dict:
    """The latest sweep's headlines for these tickers (each sweep is handed over once), for watcher.evaluate."""
    with _NEWS["lock"]:
        r, _NEWS["result"] = _NEWS["result"], None
    if not r:
        return {}
    want = set(symbols)
    return {s: v for s, v in r["by_symbol"].items() if s in want}


def _load_state(today: str) -> dict:
    st = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    if st.get("day") != today:                  # new trading day: reset per-day memory, keep news seen
        st = {"day": today, "news_seen": st.get("news_seen", {})}
    return st


def _proposal_forge():
    """The Warden's chat proposals reach the Fox's forge even when a forge or hunt was running when he proposed."""
    while True:
        try:
            from dreadfox import warden_study
            warden_study.forge_proposals(log=lambda m: print(f"watcher: {m}", flush=True))
        except Exception as e:
            print(f"watcher: proposal forge check failed: {e}", flush=True)
        time.sleep(180)


def main():
    import rh_individual.broker as broker
    cfg = game.cfg()
    TRIG_DIR.mkdir(parents=True, exist_ok=True)
    proc = None
    pending = []
    threading.Thread(target=_news_desk, args=(broker,), daemon=True, name="news-desk").start()
    threading.Thread(target=_proposal_forge, daemon=True, name="proposal-forge").start()
    logged_in = False
    last_ward_check = 0.0
    while True:
        cfg = game.cfg()
        t = cfg["triggers"]
        now = datetime.now(ET)
        start, end = (datetime.strptime(x, "%H:%M").time() for x in t["active_hours_et"])
        if now.weekday() >= 5 or not (start <= now.time() <= end):
            if time.time() - last_ward_check > 15 * 60:       # keep the Brink Ward status current off-hours
                last_ward_check = time.time()
                try:
                    from dreadfox import wards
                    wards.status_from_account(max_age_min=14)
                except Exception as e:
                    print(f"watcher: off-hours ward check failed: {e}", flush=True)
                try:                                   # level-ups are the watcher's job, not the Fox's
                    game.level_up_if_ready(log=lambda m: print(f"watcher: {m}", flush=True))
                except Exception as e:
                    print(f"watcher: level-up check failed: {e}", flush=True)
            _overnight_items(broker)
            try:                                   # script spells that run around the clock (they trade only in their approved hours)
                from dreadfox import spell_scripts
                spell_scripts.tick(broker, {}, {}, log=lambda m: print(f"watcher: {m}", flush=True), trading=False)
            except Exception as e:
                print(f"watcher: script spell error {type(e).__name__}: {e}", flush=True)
            time.sleep(60)
            continue
        if not logged_in:
            try:
                broker.login()
                logged_in = True
                rh_status("connected")
            except Exception as e:                   # not logged in yet: wait for the user
                rh_status("needs_login", str(e))
                print(f"watcher: login unavailable ({e}); retrying in 2 min", flush=True)
                time.sleep(120)
                continue
        rh = broker.rh
        st = _load_state(now.date().isoformat())
        try:
            lim = json.loads((game.STATE / "limits.json").read_text())
            positions = {}
            from rh_individual.local_settings import get as local
            acct_no = local("trading_account")
            for p in rh.get_open_stock_positions(account_number=acct_no) or []:
                q = float(p["quantity"])
                if q > 0:
                    positions[rh.get_symbol_by_url(p["instrument"])] = {
                        "qty": q, "avg_cost": float(p.get("average_buy_price") or 0)}
            unknown = [x for x in positions if x not in cfg.get("assets", {})]
            if unknown and cfg.get("classify", {}).get("auto_add_traded_tickers", True):
                from dreadfox import classify
                for k in classify.add_to_universe(unknown, rh):
                    print(f"watcher: auto-classified {k['symbol']} -> {k['sector']} / {k.get('item_type')}"
                          + ("" if k.get("confident") else " (NEEDS REVIEW)"), flush=True)
                cfg = game.cfg()
                game.sync()
            raids = raid.open_raids()
            symbols = sorted(set(lim["allowlist"]) | set(positions) | {r["symbol"] for r in raids})
            if not symbols:
                time.sleep(t["poll_quotes_sec"])
                continue
            quotes = _fetch(rh, symbols)
            try:
                ratchet.run(broker, positions, quotes, log=lambda m: print(f"watcher: {m}", flush=True))
            except Exception as e:
                print(f"watcher: ratchet error {type(e).__name__}: {e}", flush=True)
            try:
                pending += scan_triggers(st, cfg, rh, quotes)
            except Exception as e:
                print(f"watcher: scan error {type(e).__name__}: {e}", flush=True)
            try:
                pending += scalp_triggers(st, cfg, rh, broker, quotes, positions)
            except Exception as e:
                print(f"watcher: scalp error {type(e).__name__}: {e}", flush=True)
            try:                                   # keep the widget's health bar live between runs
                prof = rh.load_account_profile(account_number=acct_no)
                game.write_account({"account": acct_no, "cash": float(prof["portfolio_cash"]),
                                    "positions": [{"symbol": s_, "qty": p_["qty"], "avg_cost": p_["avg_cost"],
                                                   "price": quotes[s_]["price"]}
                                                  for s_, p_ in positions.items() if s_ in quotes]})
                game.sync()
                try:                               # one pool: shares the user bought become the Fox's to manage
                    for a_ in raid.adopt_user_shares(positions, log=lambda m: print(f"watcher: {m}", flush=True)):
                        from dreadfox import chat
                        chat.append("fox", f"🤝 Adopted {a_['qty']:g} {a_['symbol']} you bought (average cost "
                                           f"{a_['entry']:.2f}): I manage them with the rest of our shares now.")
                except Exception as e:
                    print(f"watcher: adopt error {type(e).__name__}: {e}", flush=True)
                game.level_up_if_ready(log=lambda m: print(f"watcher: {m}", flush=True))
                try:
                    from dreadfox import wards
                    pending += wards.run(broker, float(prof["portfolio_cash"]), positions, quotes,
                                         log=lambda m: print(f"watcher: {m}", flush=True))
                except Exception as e:
                    print(f"watcher: wards error {type(e).__name__}: {e}", flush=True)
            except Exception as e:
                print(f"watcher: account refresh failed: {e}", flush=True)
            try:
                from dreadfox import twilight
                twilight.run(broker, positions, log=lambda m: print(f"watcher: {m}", flush=True))
            except Exception as e:
                print(f"watcher: twilight error {type(e).__name__}: {e}", flush=True)
            try:                                   # deployed gadgets trade on their own rules
                from dreadfox import gadget_exec
                gadget_exec.tick(broker, positions, quotes, log=lambda m: print(f"watcher: {m}", flush=True))
            except Exception as e:
                print(f"watcher: enchanted-item error {type(e).__name__}: {e}", flush=True)
            try:                                   # action spells the Fox cast on the user's command
                from dreadfox import spell_rules
                pending += spell_rules.tick(broker, positions, quotes, log=lambda m: print(f"watcher: {m}", flush=True),
                                            watchlist=lim["allowlist"])
            except Exception as e:
                print(f"watcher: spell error {type(e).__name__}: {e}", flush=True)
            try:                                   # script spells: the Fox's sandboxed tools (facts, order requests)
                from dreadfox import spell_scripts
                pending += spell_scripts.tick(broker, positions, quotes,
                                              log=lambda m: print(f"watcher: {m}", flush=True))
            except Exception as e:
                print(f"watcher: script spell error {type(e).__name__}: {e}", flush=True)
            # news on holdings / open raids wakes the Fox only with triggers.news_wakes_fox (off: the user,
            # 2026-12-02); otherwise the news desk keeps it and his next loop gets it (news.md --for-run)
            watch = set(positions) | {r["symbol"] for r in raids}
            pending += evaluate(st, cfg, quotes, positions, raids, _news_triggers(t, watch))
        except Exception as e:
            print(f"watcher: poll error {type(e).__name__}: {e}", flush=True)
            if "401" in str(e) or "login" in str(e).lower():
                logged_in = False
                broker.reset_login()
                rh_status("needs_login", str(e))

        running = proc is not None and proc.poll() is None
        if pending and not running:
            nowl = datetime.now().astimezone()
            fire = [p for p in pending if allowed(st, cfg, p, nowl)]
            if fire:
                f = TRIG_DIR / f"{nowl:%Y%m%d-%H%M%S}.json"
                f.write_text(json.dumps(fire, indent=2))
                for p in fire:
                    st.setdefault("cooldown", {})[f"{p['kind']}:{p['symbol']}"] = nowl.isoformat()
                st["last_run"] = nowl.isoformat()
                st["runs_today"] = st.get("runs_today", 0) + 1
                summary = "; ".join(f"{p['kind']} {p['symbol']}" for p in fire)
                print(f"watcher: waking the Fox: {summary}", flush=True)
                proc = subprocess.Popen([str(RUNNER), "event", str(f)])
                pending = [p for p in pending if p not in fire]
            pending = pending[-50:]
        STATE_FILE.write_text(json.dumps(st, indent=2))
        time.sleep(t["poll_quotes_sec"])


if __name__ == "__main__":
    sys.exit(main())
