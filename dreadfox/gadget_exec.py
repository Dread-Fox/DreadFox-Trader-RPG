"""The gadget watcher: trades the gadgets the Fox deployed, by their rules, without waking the Fox.

Called by the watcher every poll during the regular session (dreadfox/watcher.py). For each deployed
gadget (gadgets.deployed()):
- entries: when the gadget's timeframe closes a bar and its entry fires, buy at market (= the next bar's
  open, as in the backtest). Daily gadgets are judged at the open on the previous day's completed bar.
- exits: target / trailing stop / (Blood Price) stop on the live price; time stop and exit signals at a
  bar close; flat-by-the-close at 15:58 ET. Under the Oath nothing sells below cost + min lock.
- every order goes through the broker's guards; no buys under the kill switch or a blocking ward;
  at most gadgets.live.max_open gadget trades at once, each at most gadgets.live.pct_of_hp of HP.
- every fill is journaled (rationale "gadget:<GID> <title>") and told to the Fox in chat.
"""
import json
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from dreadfox import backtest, bars, game, gadgets, recipes

ET = ZoneInfo("America/New_York")
STATE_F = game.STATE / "gadget_exec.json"
KILL = game.STATE.parent / "KILL"


def _load() -> dict:
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def _save(s: dict):
    STATE_F.write_text(json.dumps(s, indent=1))


def _tell(msg: str):
    from dreadfox import chat
    chat.append("system", f"⚙ {msg}", note=True)


def _completed(rows: list, tf: str, now: float) -> list:
    return [b for b in rows if recipes._epoch(b["date"], tf) <= now]


def _data(rec: dict, sym: str, now: float, fresh_cache: dict) -> dict:
    """Archive bars + Robinhood's latest window for every timeframe the recipe reads (completed bars only)."""
    tfs = {rec.get("tf", "1d")}
    for c in rec["entry"] + rec["exit"].get("exit_on", []):
        if c.get("tf"):
            tfs.add(c["tf"])
    out = {}
    for tf in tfs:
        arch = {b["date"]: b for b in bars.load(sym, tf)}
        if tf != "1d":
            k = (tf, sym)
            if k not in fresh_cache:
                try:
                    fresh_cache[k] = bars.fetch([sym], tf).get(sym, [])
                except Exception:
                    fresh_cache[k] = []
            for r in fresh_cache[k]:
                arch[r[0]] = {"date": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]}
        out[tf] = _completed([arch[d] for d in sorted(arch)], tf, now)
    return out


def _fill(broker, res: dict, fallback: float) -> float:
    oid = (res or {}).get("id")
    if not oid:
        return fallback
    for _ in range(10):
        o = broker.order_status(oid)
        if o.get("state") == "filled" and o.get("average_price"):
            return float(o["average_price"])
        time.sleep(2)
    return fallback


def _close(trade: dict, px: float, reason: str):
    from dreadfox import signals
    stop_ref = trade["entry"] * (1 - game.cfg()["strategy"]["initial_stop_pct"] / 100)
    game.append("close", trade_id=trade["trade_id"], exit=float(px), reason=reason,
                r=signals.r_multiple(trade["entry"], stop_ref, float(px)), rule_breaks=[])
    game.sync()


def _patience_level(rec: dict, sym: str, tr: dict, floor: float, ts: float, cache: dict):
    """Hunter's Patience stop for an open gadget trade: peak - k x ATR (k by trend) once the gain passed
    act_atr x ATR%, never below the Oath floor. None while not active."""
    pp = rec["exit"]["patience"]
    days = _data({"tf": "1d", "entry": [], "exit": {}}, sym, ts, cache).get("1d") or []
    if len(days) < 60:
        return None
    S = recipes.Series(days, "1d")
    i = len(days) - 1
    a = S.atr(14)[i]
    if not a or (tr["peak"] / tr["entry"] - 1) * 100 < pp["act_atr"] * a / S.c[i] * 100:
        return None
    k = {"strong_up": pp["k_strong"], "up": pp["k_up"], "weakening": pp["k_weak"], "down": pp["k_down"]}.get(S.trend(i), pp["k_up"])
    return max(tr["peak"] - k * a, floor or 0)


import contextlib
import fcntl


@contextlib.contextmanager
def _locked():
    """One writer of the item watcher's state at a time (a takeover must not be undone by a pass in progress)."""
    game.STATE.mkdir(exist_ok=True)
    with open(STATE_F.with_suffix(".lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def tick(broker, positions: dict, quotes: dict, log=print, now: datetime | None = None):
    with _locked():
        return _tick(broker, positions, quotes, log, now)


def _tick(broker, positions: dict, quotes: dict, log=print, now: datetime | None = None):
    dep = gadgets.deployed()
    st = _load()
    if not dep and not any(v.get("trade") for v in st.values()):
        return
    now = now or datetime.now(timezone.utc)
    et = now.astimezone(ET)
    if et.weekday() >= 5 or not (et.replace(hour=9, minute=30, second=0) <= et <= et.replace(hour=16, minute=0, second=0)):
        return
    if KILL.exists():
        return
    lib = gadgets.load()
    cfg, bt = gadgets.cfg(), backtest.settings()
    ts = now.timestamp()
    fresh = {}
    open_trades = sum(1 for v in st.values() if v.get("trade"))
    live = {gadgets.key(a["gid"], a["symbol"]): a for a in dep}
    for k in set(live) | {k for k, v in st.items() if v.get("trade")}:
        a = live.get(k)
        g, sym = k.split("|")
        rec = lib["recipes"].get(g, {}).get("recipe")
        if not rec:
            continue
        s = st.setdefault(k, {})
        px = (quotes.get(sym) or {}).get("price")
        if not px:
            continue
        ex, tf = rec["exit"], rec.get("tf", "1d")
        tr = s.get("trade")
        # ---- price-level exits on the live price ----
        if tr:
            held_qty = (positions.get(sym) or {}).get("qty", 0)
            if held_qty < tr["qty"] * 0.999:                   # shares sold elsewhere (Fox, a ward, a stop)
                _close(tr, px, "shares no longer held (sold outside the enchanted item)")
                log(f"gadget {g} {sym}: trade closed outside the gadget")
                s.pop("trade")
                continue
            tr["peak"] = max(tr.get("peak", tr["entry"]), px)
            floor = tr["entry"] * (1 + bt["min_lock_pct"] / 100) if bt["oath"] else 0
            why = None
            if ex["target_pct"] and px >= tr["entry"] * (1 + ex["target_pct"] / 100):
                why = f"target +{ex['target_pct']:g}%"
            elif ex["trail_pct"] and tr["peak"] >= tr["entry"] * (1 + ex["trail_after_pct"] / 100) and \
                    px <= max(tr["peak"] * (1 - ex["trail_pct"] / 100), floor or 0):
                why = f"trailing stop {ex['trail_pct']:g}%"
            elif ex.get("patience") and (lvl := _patience_level(rec, sym, tr, floor, ts, fresh)) and px <= lvl:
                why = "Hunter's Patience trailing stop"
            elif not bt["oath"] and ex["stop_pct"] and px <= tr["entry"] * (1 - ex["stop_pct"] / 100):
                why = f"stop -{ex['stop_pct']:g}%"
            elif s.get("pending_exit"):
                why = s["pending_exit"]
            elif ex.get("flat_eod") and (et.hour, et.minute) >= (15, 58):
                why = "flat by the close"
            if why and px >= floor:
                try:
                    res = broker.exit_market(sym, tr["qty"], f"gadget {g}: {why}")
                    fill = _fill(broker, res, px)
                    _close(tr, fill, f"gadget {g}: {why}")
                    _tell(f"{gadgets.title(g, lib)} sold {tr['qty']} {sym} at {fill:.2f} ({why}; "
                          f"{(fill / tr['entry'] - 1) * 100:+.2f}%)")
                    log(f"gadget {g} {sym}: sold ({why})")
                    s.pop("trade")
                    s.pop("pending_exit", None)
                    open_trades -= 1
                    tr = None
                except Exception as e:
                    log(f"gadget {g} {sym}: sell refused: {e}")
            elif why and not s.get("pending_exit"):
                s["pending_exit"] = why                        # wait for the price to clear the Oath floor
        # ---- bar-close decisions ----
        if a is None:                                          # recalled: only manage its open trade
            continue
        data = _data(rec, sym, ts, fresh)
        base = data.get(tf) or []
        if len(base) < backtest.WARMUP:
            continue
        last = base[-1]["date"]
        if tf == "1d":
            if s.get("judged_day") == et.date().isoformat():
                continue
            s["judged_day"] = et.date().isoformat()
        elif s.get("last_bar") == last:
            continue
        s["last_bar"] = last
        ms = recipes.Multi(data, tf)
        i = len(base) - 1
        if tr:
            tr["bars"] = tr.get("bars", 0) + 1
            if not s.get("pending_exit"):
                if ex["time_stop_bars"] and tr["bars"] >= ex["time_stop_bars"] and not (
                        ex.get("protect_uptrend") and ms.b.trend(i) in ("up", "strong_up")):
                    s["pending_exit"] = "time stop"
                elif ex["exit_on"] and any(ms.check(c, i) for c in ex["exit_on"]):
                    s["pending_exit"] = "exit signal"
            continue
        if open_trades >= cfg["max_open"] or not ms.all(rec["entry"], i):
            continue
        try:
            from dreadfox import wards
            ward = wards.blocking()
        except Exception:
            ward = None
        if ward:
            log(f"gadget {g} {sym}: entry fired but a ward blocks buys ({ward})")
            continue
        hp = game.sync()["sheet"]["hp"]
        qty = int(hp * cfg["pct_of_hp"] / 100 // px)
        if qty < 1:
            continue
        try:
            res = broker.buy_market(sym, qty, f"gadget {g} {gadgets.title(g, lib)}: entry")
            fill = _fill(broker, res, px)
            from dreadfox import raid
            tid = raid.record_open(sym, qty, fill, "none", (res or {}).get("id", "dry-run"),
                                   rationale=f"gadget:{g} {gadgets.title(g, lib)}")
            s["trade"] = {"trade_id": tid, "qty": qty, "entry": fill, "peak": fill, "bars": 0, "opened": now.isoformat()}
            open_trades += 1
            _tell(f"{gadgets.title(g, lib)} bought {qty} {sym} at {fill:.2f} (its {tf} entry fired)")
            log(f"gadget {g} {sym}: bought {qty} at {fill:.2f}")
        except Exception as e:
            log(f"gadget {g} {sym}: buy refused: {e}")
    _save(st)


# ---------------- what the Fox must know about his gadgets at work ----------------

def release(g: str, sym: str, why: str = "", by: str = "fox") -> dict | None:
    """Hand an item's open trade over to the Fox: the item watcher stops managing those shares (no exits by the
    item's rules any more); the Fox manages them like his own holdings. Returns the released trade, or None."""
    with _locked():
        st = _load()
        k = gadgets.key(g, sym)
        tr = (st.get(k) or {}).get("trade")
        if not tr:
            return None
        st[k].pop("trade", None)
        st[k].pop("pending_exit", None)
        _save(st)
    game.append("gadget_released", gadget=g, symbol=sym.upper(), qty=tr["qty"], entry=tr["entry"], why=why, by=by)
    return tr


def takeover(g: str, sym: str, why: str = "", by: str = "fox") -> str:
    """Recall the item from the ticker (if deployed) and release its open trade to the Fox."""
    out = []
    try:
        gadgets.recall(g, sym, why or "taken over by the Fox", by)
        out.append(f"{gadgets.title(g)} recalled from {sym.upper()}")
    except ValueError:
        out.append(f"{gadgets.title(g)} was not deployed on {sym.upper()}")
    tr = release(g, sym, why, by)
    out.append(f"its open trade ({tr['qty']:g} shares from {tr['entry']:.2f}) is now the Fox's to manage" if tr
               else "it had no open trade")
    msg = "; ".join(out)
    try:
        from dreadfox import chat
        chat.append("system", f"🛡 {msg}.", note=True)
    except Exception:
        pass
    return msg


def open_trades() -> list:
    """Open gadget trades: [{gid, symbol, qty, entry, opened, bars, pending_exit, deployed}]."""
    st, out = _load(), []
    dep = {gadgets.key(a["gid"], a["symbol"]) for a in gadgets.deployed()}
    for k, v in st.items():
        tr = v.get("trade")
        if tr:
            g, sym = k.split("|")
            out.append({"gid": g, "symbol": sym, "qty": tr["qty"], "entry": tr["entry"], "opened": tr.get("opened"),
                        "bars": tr.get("bars", 0), "peak": tr.get("peak"), "pending_exit": v.get("pending_exit"),
                        "trade_id": tr.get("trade_id"), "deployed": k in dep})
    return out


def shares_by_symbol() -> dict:
    """{SYM: shares held by open gadget trades} (the rest of a position is the Fox's own)."""
    out = {}
    for t in open_trades():
        out[t["symbol"]] = out.get(t["symbol"], 0) + t["qty"]
    return out


def status_md() -> str:
    d = gadgets.load()
    dep = gadgets.deployed()
    trades = open_trades()
    today = datetime.now(ET).date().isoformat()
    fills = [e for e in game.read_journal() if e.get("ts", "")[:10] >= today and (
        str(e.get("rationale", "")).startswith("gadget:") or str(e.get("reason", "")).startswith("gadget "))]
    if not dep and not trades:
        return ("- No enchanted items are deployed and none has an open trade. Every position and order is yours (your own "
                "raids, skills and the watcher's ratchet/wards).")
    out = []
    for a in dep:
        r = d["recipes"].get(a["gid"], {}).get("recipe", {})
        out.append(f"- **Deployed:** {gadgets.title(a['gid'], d)} ({a['gid']}) on **{a['symbol']}**, {r.get('tf', '1d')} "
                   f"bars: {recipes.describe(r)}")
    for t in trades:
        out.append(f"- **Open enchanted-item trade:** {t['qty']} {t['symbol']} bought at {t['entry']:.2f} by "
                   f"{gadgets.title(t['gid'], d)} ({t['gid']}), {t['bars']} bars held"
                   + (f", exit pending: {t['pending_exit']}" if t["pending_exit"] else "")
                   + ("" if t["deployed"] else " (recalled: the watcher still manages this trade until it exits)"))
    for e in fills[-10:]:
        out.append(f"- Today: {e['event']} {e.get('symbol', '')} {e.get('qty', '')} "
                   f"@ {e.get('entry', e.get('exit', ''))} ({e.get('rationale', e.get('reason', ''))})")
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["status-md"]:
        print(status_md())
    elif sys.argv[1:2] == ["shares"]:
        print(json.dumps(shares_by_symbol()))
    else:
        print("usage: python -m dreadfox.gadget_exec status-md | shares   (or: python -m dreadfox.items status)")
