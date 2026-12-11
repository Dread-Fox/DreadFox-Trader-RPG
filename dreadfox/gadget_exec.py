"""The gadget watcher: trades the gadgets the Fox deployed, by their rules, without waking the Fox.

Called by the watcher every poll during the regular session (dreadfox/watcher.py). For each deployed
gadget (gadgets.deployed()):
- entries: when the gadget's timeframe closes a bar and its entry fires, buy at market (= the next bar's
  open, as in the backtest). Daily gadgets are judged at the open on the previous day's completed bar.
- exits: target / trailing stop / (Blood Price) stop on the live price; time stop and exit signals at a
  bar close; flat-by-the-close at 15:58 ET. Under the Oath nothing sells below cost + min lock.
- every order goes through the broker's guards; no buys under the kill switch or a blocking ward; no limit on
  how many item trades are open. Sizes are dynamic (dreadfox/pairs.py): a ticker of an active inverse pair buys
  from its share of the pair budget, any other from gadgets.live.pct_of_hp of HP, both x the item's conviction.
- every fill is journaled (rationale "gadget:<GID> <title>") and told to the Fox in chat.
"""
import contextlib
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
    tfs = set(recipes.timeframes(rec))
    out = {}
    ext = rec.get("session") == "24h"                   # the same bars its backtest read
    for tf in tfs:
        arch = {b["date"]: b for b in bars.load(sym, tf, ext=ext)}
        if tf != "1d":
            k = (tf, sym)
            if k not in fresh_cache:
                try:
                    fresh_cache[k] = bars.fetch([sym], tf, bounds="24_5" if ext else "regular").get(sym, [])
                except Exception:
                    fresh_cache[k] = []
            fresh = bars.with_flags(fresh_cache[k], tf) if ext else [
                {"date": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]}
                for r in fresh_cache[k]]
            for b in fresh:
                arch[b["date"]] = b
        out[tf] = _completed([arch[d] for d in sorted(arch)], tf, now)
    return out


def _fill(broker, res: dict, fallback: float, qty: int = 0) -> tuple:
    """(shares filled, average price) of a market order. A refused / cancelled order with nothing filled is 0
    shares (it used to be recorded as bought). Still working after 20 s: assumed filled at the quote."""
    oid = (res or {}).get("id")
    if not oid:
        return qty, fallback                           # dry run
    for _ in range(10):
        o = broker.order_status(oid)
        if o.get("state") == "filled" and o.get("average_price"):
            return int(float(o.get("cumulative_quantity") or qty)), float(o["average_price"])
        if o.get("state") in ("rejected", "cancelled", "failed"):
            done = int(float(o.get("cumulative_quantity") or 0))
            return done, float(o.get("average_price") or fallback)
        time.sleep(2)
    return qty, fallback


def _close(trade: dict, px: float, reason: str):
    """Close the item's trade in the journal: every layer (scaling in records each buy as its own trade)."""
    from dreadfox import signals
    for lay in trade.get("layers") or [{"trade_id": trade["trade_id"], "entry": trade["entry"]}]:
        stop_ref = lay["entry"] * (1 - game.cfg()["strategy"]["initial_stop_pct"] / 100)
        game.append("close", trade_id=lay["trade_id"], exit=float(px), reason=reason,
                    r=signals.r_multiple(lay["entry"], stop_ref, float(px)), rule_breaks=[])
    game.sync()


def _first(tr: dict) -> float:
    """The first buy's price: trails switch on from it, so a dip buy (a lower average cost) changes no trail."""
    return float((tr.get("layers") or [{}])[0].get("entry") or tr["entry"])


def _ref(tr: dict) -> float:
    """The price the item's own targets and stops are measured from: the average cost of the shares the item bought
    itself, so the user's shares taken in follow its signals exactly as they would have fired without them. A trade
    started from the user's shares has only those: their cost (as if the item had bought them)."""
    own = [x for x in tr.get("layers") or [] if not x.get("adopted") and x.get("qty", 0) > 0]
    if not own:
        return float(tr["entry"])
    return sum(x["qty"] * x["entry"] for x in own) / sum(x["qty"] for x in own)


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
    if not a or (tr["peak"] / _first(tr) - 1) * 100 < pp["act_atr"] * a / S.c[i] * 100:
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
    cfg, bt = gadgets.cfg(), backtest.settings()
    ph = recipes.phase_of(now)                         # regular / extended / overnight / closed
    if ph == "closed" or (ph != "regular" and cfg["trade_hours"] == "regular"):
        return
    if KILL.exists():
        return
    lib = gadgets.load()
    ts = now.timestamp()
    fresh = {}
    open_trades = sum(1 for v in st.values() if v.get("trade"))
    live = {gadgets.key(a["gid"], a["symbol"]): a for a in dep}
    for k in sorted(set(live) | {k for k, v in st.items() if v.get("trade")}):   # a fixed order: repeatable
        a = live.get(k)
        g, sym = k.split("|")
        rec = lib["recipes"].get(g, {}).get("recipe")
        if not rec:
            continue
        s = st.setdefault(k, {})
        if ph not in _hours(rec, sym, broker, cfg):    # e.g. the overnight market on a ticker that has none
            continue
        px = (quotes.get(sym) or {}).get("price")
        if ph != "regular" and hasattr(broker, "price"):
            try:
                px = broker.price(sym)                 # the live pre-market / after-hours / overnight price
            except Exception:
                pass
        if not px:
            continue
        ex, tf = rec["exit"], rec.get("tf", "1d")
        tr = s.get("trade")
        # ---- price-level exits on the live price ----
        held_qty = (positions.get(sym) or {}).get("qty", 0)
        if tr and held_qty < tr["qty"] * 0.999:                # shares sold elsewhere (Fox, a ward, a stop)
            _close(tr, px, "shares no longer held (sold outside the enchanted item)")
            log(f"gadget {g} {sym}: trade closed outside the gadget")
            s.pop("trade")
            continue
        busy = any(k2 != k and k2.split("|")[1] == sym and v2.get("trade") for k2, v2 in st.items())
        if tr or (a is not None and not busy):                 # an item that is on, or holding: the user's shares too
            had = tr is not None
            tr = _absorb_adopted(st, g, lib, sym, tr, held_qty, px, now, log)
            if tr and not had:
                s["trade"] = tr
                s.pop("pending_exit", None)
                s.pop("cool", None)
                open_trades += 1
        if tr:
            tr["peak"] = max(tr.get("peak", tr["entry"]), px)
            floor = tr["entry"] * (1 + bt["min_lock_pct"] / 100) if bt["oath"] else 0
            if tr.get("pieces") and _sell_pieces(broker, log, g, lib, sym, tr, px, floor, ex, ph):
                s.pop("trade")                                 # the last piece sold the last share
                s.pop("pending_exit", None)
                if ex.get("cooldown_bars"):
                    s["cool"] = ex["cooldown_bars"]
                open_trades -= 1
                continue
            why = None
            if ex["target_pct"] and px >= _ref(tr) * (1 + ex["target_pct"] / 100):
                why = f"target +{ex['target_pct']:g}%"
            elif ex["trail_pct"] and tr["peak"] >= _first(tr) * (1 + ex["trail_after_pct"] / 100) and \
                    px <= max(tr["peak"] * (1 - ex["trail_pct"] / 100), floor or 0):
                why = f"trailing stop {ex['trail_pct']:g}%"
            elif ex.get("patience") and (lvl := _patience_level(rec, sym, tr, floor, ts, fresh)) and px <= lvl:
                why = "Hunter's Patience trailing stop"
            elif not bt["oath"] and ex["stop_pct"] and px <= _ref(tr) * (1 - ex["stop_pct"] / 100):
                why = f"stop -{ex['stop_pct']:g}%"
            elif not bt["oath"] and ex["atr_stop"] and tr.get("atr") and px <= _ref(tr) - ex["atr_stop"] * tr["atr"]:
                why = f"ATR stop {ex['atr_stop']:g}xATR"
            elif s.get("pending_exit"):
                why = s["pending_exit"]
            elif ex.get("flat_eod") and ph == "regular" and (et.hour, et.minute) >= (15, 58):
                why = "flat by the close"
            if why and px >= floor:
                try:
                    done, fill, _ = _order(broker, "sell", sym, tr["qty"], f"gadget {g}: {why}", ph, px)
                    if done < tr["qty"]:                       # off-hours: only part filled (or none)
                        if done > 0:
                            _shrink(tr, done)
                            log(f"gadget {g} {sym}: sold {done} of the position ({why}); the rest next time")
                        s["pending_exit"] = why
                        raise RuntimeError(f"{tr['qty']} shares still to sell")
                    _close(tr, fill, f"gadget {g}: {why}")
                    _tell(f"{gadgets.title(g, lib)} sold {tr['qty']} {sym} at {fill:.2f} ({why}; "
                          f"{(fill / tr['entry'] - 1) * 100:+.2f}%)")
                    log(f"gadget {g} {sym}: sold ({why})")
                    s.pop("trade")
                    s.pop("pending_exit", None)
                    if ex.get("cooldown_bars"):
                        s["cool"] = ex["cooldown_bars"]          # no new buy for this many bars
                    open_trades -= 1
                    tr = None
                except Exception as e:
                    log(f"gadget {g} {sym}: sell refused: {e}")
            elif why and not s.get("pending_exit"):
                s["pending_exit"] = why                        # wait for the price to clear the Oath floor
        # ---- bar-close decisions ----
        if a is None and not tr:                               # off, nothing open: nothing to do
            continue                                   # (off with an open trade: every sell rule still runs; no buys)
        data = _data(rec, sym, ts, fresh)
        base = data.get(tf) or []
        if len(base) < backtest.WARMUP:
            continue
        last = base[-1]["date"]
        if tf == "1d":
            if s.get("judged_day") == et.date().isoformat():
                if s.get("want_buy") == last and not tr and a is not None:     # today's signal still stands
                    if _try_entry(broker, log, g, lib, sym, s, st, k, rec, px, ph, cfg, fresh,
                                  recipes.Multi(data, tf), len(base) - 1, now):
                        open_trades += 1
                continue
            s["judged_day"] = et.date().isoformat()
        elif s.get("last_bar") == last:
            if s.get("want_buy") == last and not tr and a is not None:     # the signal of this bar stands
                if _try_entry(broker, log, g, lib, sym, s, st, k, rec, px, ph, cfg, fresh,
                              recipes.Multi(data, tf), len(base) - 1, now):
                    open_trades += 1
            continue
        prev, s["last_bar"] = s.get("last_bar"), last
        ms = recipes.Multi(data, tf)
        if tr and rec.get("session") == "24h" and tf != "1d" and (ex["exit_on"] or ex.get("scale_out_on")):
            # the sell rules (and arming) also watch the extended-hours bars since the last look, as in the
            # backtest; a sell decided there waits for the market (the price check above sells at the next tick)
            dates = [b["date"] for b in base]
            for j in range(dates.index(prev) + 1 if prev in dates else len(base) - 1, len(base)):
                if not base[j].get("judge", True):
                    hit = bool(ex["exit_on"]) and ms.exit_hit(ex["exit_on"], j, tr.setdefault("armed", {}))
                    if hit and not s.get("pending_exit") and tr.get("bars", 0) >= ex.get("min_hold_bars", 0):
                        s["pending_exit"] = "exit signal (outside regular hours)"
                    if ex.get("scale_out_on"):
                        _place_piece(log, g, sym, tr, s, ex, ms, base, j)
        if not base[-1].get("judge", True) and ph == "regular":   # in regular hours, as in the backtest: no
            continue                                   # decision on a bar that closed outside them (it feeds the
        #                                                indicators); outside them items trade, so every bar decides
        i = len(base) - 1
        if tr:
            tr["bars"] = tr.get("bars", 0) + 1
            hit = bool(ex["exit_on"]) and ms.exit_hit(ex["exit_on"], i, tr.setdefault("armed", {}))
            if not s.get("pending_exit") and tr["bars"] >= ex.get("min_hold_bars", 0):
                if ex["time_stop_bars"] and tr["bars"] >= ex["time_stop_bars"] and not (
                        ex.get("protect_uptrend") and ms.b.trend(i) in ("up", "strong_up")):
                    s["pending_exit"] = "time stop"
                elif hit:
                    s["pending_exit"] = "exit signal"
            if ex.get("scale_out_on"):                     # scaling out: a piece of the original position
                _place_piece(log, g, sym, tr, s, ex, ms, base, i)
            L = ex.get("max_layers", 1)
            if L > 1:                                      # scaling in: a fresh buy signal adds a layer
                sig = ms.entry(rec, i)
                lays = tr.setdefault("layers", [{"trade_id": tr["trade_id"], "qty": tr["qty"], "entry": tr["entry"],
                                                 "bar": 0}])
                if (sig and not s.get("sig") and len(lays) < L and not s.get("pending_exit") and a is not None
                        and tr["bars"] - lays[-1].get("bar", 0) >= ex.get("layer_gap_bars", 0)
                        and px <= lays[-1]["entry"] * (1 - ex.get("add_below_pct", 0) / 100)):
                    _add_layer(broker, log, g, lib, sym, tr, px, cfg, L, ph, fresh)
                s["sig"] = sig
            continue
        for x in ("want_buy", "want_why", "retry_at"):     # a new bar decides afresh
            s.pop(x, None)
        if s.get("cool"):                              # cooldown after a sell, counted in decision bars
            s["cool"] -= 1
            continue
        sig = ms.entry(rec, i)
        s["sig"] = sig
        if not sig:
            continue
        s["want_buy"] = last                           # the buy this signal calls for, until it goes through
        s.pop("want_why", None)
        if _try_entry(broker, log, g, lib, sym, s, st, k, rec, px, ph, cfg, fresh, ms, i, now):
            open_trades += 1
    _save(st)


def _try_entry(broker, log, g: str, lib: dict, sym: str, s: dict, st: dict, k: str, rec: dict, px: float, ph: str,
               cfg: dict, fresh: dict, ms, i: int, now: datetime) -> bool:
    """Buy on an entry signal: checks (another item on the ticker, wards), size (pair/base x conviction, War
    Council room, this ticker's margin requirement), the order, the journal. True when shares were bought.
    A buy that does not go through stays wanted (s["want_buy"]) and is tried again every watcher pass (each
    minute) until shares are bought or the next bar decides again; a reason is logged once, not every minute."""
    ex, tf = rec["exit"], rec.get("tf", "1d")
    if s.get("retry_at", 0) > now.timestamp():
        return False

    def wait(why: str) -> bool:
        if s.get("want_why") != why:
            log(f"gadget {g} {sym}: {why}" + ("; trying again each minute while the signal stands"
                                             if s.get("want_buy") else ""))
            s["want_why"] = why
        return False
    busy = next((k2.split("|")[0] for k2, v2 in st.items()
                 if k2 != k and k2.split("|")[1] == sym and v2.get("trade")), None)
    if busy:                                           # one item per ticker: another item's trade is still open there
        return wait(f"entry fired but {busy}'s trade on {sym} is still open")
    try:
        from dreadfox import wards
        ward = wards.blocking()
    except Exception:
        ward = None
    if ward:
        return wait(f"entry fired but a ward blocks buys ({ward})")
    want, mwhy = _want(g, sym, ex.get("max_layers", 1), cfg, fresh)   # pair share or base size, x conviction
    dollars, cut = _budget(sym, want, px, fresh)        # whole shares within the War Council's room
    qty = _size(broker, dollars, px, ph)
    if qty >= 1:
        qty, mcut = _afford(broker, sym, qty, px)
        cut = mcut or cut
    if qty < 1:
        return wait(f"entry fired but {cut}: no whole share fits (${px:,.2f} each)" if cut
                    else "entry fired but the size rounds to no whole share")
    if cut:
        log(f"gadget {g} {sym}: buy cut to {qty} share(s) ({cut})")
    try:
        qty, fill, oid = _order(broker, "buy", sym, qty, f"gadget {g} {gadgets.title(g, lib)}: entry", ph, px)
    except Exception as e:
        s["retry_at"] = now.timestamp() + 300          # refused anyway: not every minute at Robinhood
        s.pop("want_why", None)
        log(f"gadget {g} {sym}: buy refused: {e}" + ("; trying again in 5 min while the signal stands"
                                                    if s.get("want_buy") else ""))
        return False
    if qty < 1:
        return wait(f"entry fired but the {ph} order did not fill")
    from dreadfox import raid
    tid = raid.record_open(sym, qty, fill, "none", oid, rationale=f"gadget:{g} {gadgets.title(g, lib)}")
    _spent(sym, qty * fill, fresh)
    s["trade"] = {"trade_id": tid, "qty": qty, "entry": fill, "peak": fill, "bars": 0, "opened": now.isoformat(),
                  "layers": [{"trade_id": tid, "qty": qty, "entry": fill, "bar": 0}], "orig_qty": qty,
                  "atr": float(ms.b.atr(ex.get("atr_period", 14))[i] or 0.0)}   # for atr_stop
    for x in ("want_buy", "want_why", "retry_at"):
        s.pop(x, None)
    _tell(f"{gadgets.title(g, lib)} bought {qty} {sym} at {fill:.2f} (its {tf} entry fired"
          + ("" if ph == "regular" else f", {ph} session") + (f"; size {mwhy}" if mwhy else "") + ")")
    log(f"gadget {g} {sym}: bought {qty} at {fill:.2f}")
    return True


def _hours(rec: dict, sym: str, broker, cfg: dict) -> set:
    """The sessions an item may trade this ticker in: regular always. An item proven trading outside regular hours
    (its recipe "hours": "24h") also trades pre-market 7:00-9:30 and after-hours 16:00-20:00 ET unless the setting
    (gadgets.live.trade_hours) is regular, and the overnight market with 24h on tickers in Robinhood's 24 Hour
    Market. Daily-bar items trade regular hours only."""
    if rec.get("tf", "1d") == "1d" or cfg.get("trade_hours", "regular") == "regular" or rec.get("hours") != "24h":
        return {"regular"}                             # only items proven trading outside regular hours do so
    out = {"regular", "extended"}
    if cfg["trade_hours"] == "24h":
        try:
            ok = broker.all_day_tradable(sym) if hasattr(broker, "all_day_tradable") else bars.all_day(sym)
        except Exception:
            ok = bars.all_day(sym)
        if ok:
            out.add("overnight")
    return out


def _council(cache: dict) -> dict:
    """The War Council's money limits for item buys, read once per watcher pass (the same numbers as the Fox's own
    buys: raid.council_report): {"room": {sector: $ left in its budget}, "cap_room": $ left under the exposure
    ceiling} or {"error": why} when they can't be read (item buys then wait: a limit that can't be read holds)."""
    if "council" not in cache:
        try:
            from dreadfox import raid
            c = game.cfg()
            mk = json.loads(raid.MARKET.read_text())["market"]
            acct = json.loads(game.ACCOUNT.read_text())
            rep = raid.council_report(c, mk, acct)
            invested = sum(float(p["qty"]) * float(p["price"]) for p in acct["positions"])
            total = invested + float(acct["cash"])
            cap = total * c.get("exposure", {}).get("max_total_invested_pct", 100.0) / 100 - invested
            on = c.get("sector_weights", {}).get("enabled", True)
            funded = [r["weight"] for r in rep["sectors"].values() if r.get("weight", 0) > 0]
            cache["council"] = {"room": {s: b["room"] for s, b in rep["budgets"].items()}, "cap_room": cap,
                                "weight": {s: r.get("weight", 0.0) for s, r in rep["sectors"].items()} if on else {},
                                "equal": 1.0 / len(funded) if on and funded else None}
        except Exception as e:
            cache["council"] = {"error": f"{type(e).__name__}: {e}"}
    return cache["council"]


def _budget(sym: str, dollars: float, px: float, cache: dict) -> tuple:
    """An item buy of `dollars` cut to the War Council's room: its sector's budget left and the room under the
    exposure ceiling (every item, the user's own switches and pins too). (dollars allowed, why not more | None)."""
    w = _council(cache)
    if "error" in w:
        return 0.0, f"the War Council can't be read ({w['error']})"
    sec = game.asset_info(sym, game.cfg())["sector"]
    room = w["room"].get(sec, 0.0)
    if _pair_alloc(sym, cache):                        # an active inverse pair: its own budget, not the sector's
        room = float("inf")
    ok = min(dollars, room, w["cap_room"])
    if ok >= dollars:
        return dollars, None
    if room <= w["cap_room"]:
        return max(ok, 0.0), f"War Council: {sec} budget has ${max(room, 0):,.0f} left"
    return max(ok, 0.0), f"exposure ceiling has ${max(w['cap_room'], 0):,.0f} left"


def _weight_mult(sym: str, cache: dict, cfg: dict) -> tuple:
    """How much bigger (or smaller) an item's buy is for its sector's War Council weight: weight / an equal share
    (1 / the number of funded sectors), kept within weight_mult_min..max. (multiplier, words for the log)."""
    if not cfg.get("weight_scaling", True):
        return 1.0, ""
    w = _council(cache)
    if "error" in w or not w.get("equal"):                 # unreadable (the buy waits anyway) or the Council is off
        return 1.0, ""
    sec = game.asset_info(sym, game.cfg())["sector"]
    wt = w["weight"].get(sec, 0.0)
    m = min(cfg.get("weight_mult_max", 3.0), max(cfg.get("weight_mult_min", 0.25), wt / w["equal"]))
    return m, f"x{m:.2f} for {sec}'s {wt:.0%} War Council weight (equal share {w['equal']:.0%})"


def _pair_alloc(sym: str, cache: dict):
    if "pairs" not in cache:
        cache["pairs"] = {}
    if sym not in cache["pairs"]:
        try:
            from dreadfox import pairs
            cache["pairs"][sym] = pairs.allocation(sym)
        except Exception:
            cache["pairs"][sym] = None
    return cache["pairs"][sym]


def _want(g: str, sym: str, layers: int, cfg: dict, cache: dict) -> tuple:
    """(dollars, words) an item's buy (one layer) should spend: dreadfox/pairs.py decides (pair share or base size,
    x the War Council weight off pairs, x the item's backtest conviction)."""
    from dreadfox import pairs
    mult, mwhy = (1.0, "") if _pair_alloc(sym, cache) else _weight_mult(sym, cache, cfg)
    want, why = pairs.item_dollars(g, sym, layers, weight_mult=mult)
    return want, "; ".join(x for x in (why, mwhy) if x)


def _spent(sym: str, dollars: float, cache: dict):
    """A buy just went through: take it off the rooms for the rest of this pass (the account file catches up)."""
    w = cache.get("council") or {}
    if "room" in w:
        sec = game.asset_info(sym, game.cfg())["sector"]
        w["room"][sec] = w["room"].get(sec, 0.0) - dollars
        w["cap_room"] -= dollars


def _size(broker, dollars: float, px: float, ph: str) -> int:
    """Whole shares for a buy; overnight at most overnight.size_pct % of it (thin market, wide spreads)."""
    if ph == "overnight" and hasattr(broker, "overnight_cfg"):
        dollars *= broker.overnight_cfg()["size_pct"] / 100
    return int(dollars // px)


def _afford(broker, sym: str, qty: int, px: float) -> tuple:
    """Cut a buy to the shares the account's margin can carry for THIS ticker (its own maintenance requirement:
    90% for SQQQ vs 25% for most), keeping the Brink Ward's cushion when the ward is on. (shares, why cut | None)."""
    if not hasattr(broker, "margin_buy_qty"):
        return qty, None
    bw = game.cfg().get("brink_ward", {})
    n, why = broker.margin_buy_qty(sym, px, reserve_pct=bw.get("block_pct", 10.0) if bw.get("enabled", True) else 0.0)
    if n is None or n >= qty:
        return qty, None
    return n, why


def _order(broker, side: str, sym: str, qty: int, reason: str, ph: str, px: float) -> tuple:
    """Buy or sell for an item: a market order in regular hours; outside them a limit order walked from the
    bid/ask midpoint (broker.session_order: guards, Oath, spread limit, unfilled rest cancelled).
    Returns (shares filled, fill price, order id)."""
    with (broker.selling_as("item") if hasattr(broker, "selling_as") else contextlib.nullcontext()):
        if ph == "regular":                            # (the item's own sell may sell its shares: broker._guard)
            if side == "buy":
                try:
                    res = broker.buy_market(sym, qty, reason)
                except Exception as e:                 # refused for margin: buy what Robinhood says fits, once
                    n = getattr(e, "max_qty", None)
                    if not n or n >= qty:
                        raise
                    qty = n
                    res = broker.buy_market(sym, qty, reason + f" (cut to {n}: Robinhood's margin limit)")
            else:
                res = broker.exit_market(sym, qty, reason)
            got, fill = _fill(broker, res, px, qty)
            return got, fill, (res or {}).get("id", "dry-run")
        r = broker.session_order(side, sym, qty, reason)
    return int(r.get("filled") or 0), float(r.get("avg_price") or px), r.get("order_id") or "dry-run"


def _place_piece(log, g: str, sym: str, tr: dict, s: dict, ex: dict, ms, base: list, i: int):
    """At a decision bar: a scale-out rule that holds gives a piece of the original position its own trail (the
    rules are called every decision bar, so arming is never missed)."""
    hit = ms.exit_hit(ex["scale_out_on"], i, tr.setdefault("so_armed", {}))
    orig = tr.setdefault("orig_qty", tr["qty"])
    pcs = tr.setdefault("pieces", [])
    free = tr["qty"] - sum(x["qty"] for x in pcs)
    if hit and not s.get("pending_exit") and free > 0 and tr.get("bars", 0) >= ex.get("min_hold_bars", 0):
        q = min(free, max(1, round(orig * ex["scale_out_pct"] / 100)))
        pcs.append({"qty": q, "hh": float(base[i]["high"]), "atr": float(ms.b.atr(ex.get("atr_period", 14))[i] or 0.0)})
        log(f"gadget {g} {sym}: scale-out piece of {q} placed (trail {ex['scale_out_trail_atr']:g}xATR)")


def _sell_pieces(broker, log, g: str, lib: dict, sym: str, tr: dict, px: float, floor: float, ex: dict,
                 ph: str) -> bool:
    """Scale-out pieces on the live price: each trails its highest price by scale_out_trail_atr x its frozen ATR
    and sells its own shares (never below the Oath floor). True when the last share went and the trade is closed."""
    for pc in list(tr["pieces"]):
        stop = max(pc["hh"] - ex["scale_out_trail_atr"] * pc["atr"], floor or 0)
        if ex["scale_out_trail_atr"] and px > stop:            # no trail (0): the piece sells right away
            pc["hh"] = max(pc["hh"], px)
            continue
        if px < floor:
            continue                                   # under the Oath: wait for the price to clear the floor
        why = (f"scale-out piece ({ex['scale_out_trail_atr']:g}xATR trail)" if ex["scale_out_trail_atr"]
               else "scale-out piece")
        try:
            done, fill, _ = _order(broker, "sell", sym, min(pc["qty"], tr["qty"]), f"gadget {g}: {why}", ph, px)
        except Exception as e:
            log(f"gadget {g} {sym}: piece sell refused: {e}")
            continue
        if done < 1:
            continue
        pc["qty"] -= done
        if pc["qty"] <= 0:
            tr["pieces"].remove(pc)
        if done >= tr["qty"]:                          # the last shares: close the journal trade
            _close(tr, fill, f"gadget {g}: {why}")
            _tell(f"{gadgets.title(g, lib)} sold its last {done} {sym} at {fill:.2f} ({why})")
            log(f"gadget {g} {sym}: last piece sold, trade closed")
            return True
        _shrink(tr, done)
        game.append("partial", symbol=sym, qty=float(done), exit=float(fill), reason=f"gadget {g}: {why}",
                    trade_id=tr["trade_id"])
        _tell(f"{gadgets.title(g, lib)} sold {done} {sym} at {fill:.2f} ({why}; {tr['qty']} left)")
        log(f"gadget {g} {sym}: sold a piece of {done} at {fill:.2f}")
    return False


def _adopted_lots(st: dict, sym: str) -> list:
    """The user's shares on this ticker that no item trade holds yet: open journal lots adopted from the user
    (raid.adopt_user_shares, at their average cost), whole shares only (items sell whole shares)."""
    from dreadfox import raid
    claimed = {lay.get("trade_id") for v in st.values() if (v or {}).get("trade")
               for lay in (v["trade"].get("layers") or [{"trade_id": v["trade"].get("trade_id")}])}
    claimed |= {t for v in st.values() for t in (v or {}).get("released", [])}   # handed to the Fox by the user
    out = []
    for o in raid.open_raids():
        q = float(o.get("qty") or 0)
        if o.get("symbol", "").upper() == sym.upper() and o["trade_id"] not in claimed and q >= 1 and q == int(q) \
                and str(o.get("rationale", "")).startswith(raid.ADOPTED):
            out.append({"trade_id": o["trade_id"], "qty": int(q), "entry": float(o["entry"])})
    return out


def _absorb_adopted(st: dict, g: str, lib: dict, sym: str, tr: dict | None, held_qty: float, px: float,
                    now: datetime, log=print) -> dict | None:
    """One pool of shares (the user's rule, 2026-12-09): shares the user buys are the items' to trade, not just the
    Fox's. On a ticker an item trades, each adopted lot joins the item's open trade as a layer (the entry becomes
    the average cost, so the Oath floor follows it; the trail still starts from the first buy); an item with no
    trade open starts one from them, without buying anything. Its sell rules then sell every share.
    Returns the trade (None when there was none and nothing to take)."""
    lots = _adopted_lots(st, sym)
    if not lots:
        return tr
    q_new = sum(x["qty"] for x in lots)
    if held_qty < q_new + (tr["qty"] if tr else 0) - 1e-6:          # not all in the account yet: next time
        return tr
    if tr is None:
        first = lots[0]
        tr = {"trade_id": first["trade_id"], "qty": 0, "entry": first["entry"], "peak": max(first["entry"], px),
              "bars": 0, "opened": now.isoformat(), "layers": [], "orig_qty": 0, "atr": 0.0, "from_user": True}
    lays = tr.setdefault("layers", [{"trade_id": tr["trade_id"], "qty": tr["qty"], "entry": tr["entry"], "bar": 0}])
    for x in lots:
        q, e = x["qty"], x["entry"]
        lays.append({**x, "bar": tr.get("bars", 0), "adopted": True})
        tr["entry"] = (tr["entry"] * tr["qty"] + e * q) / (tr["qty"] + q)
        tr["qty"] += q
        if "orig_qty" in tr:                                   # scale-out pieces size from the whole position
            tr["orig_qty"] += q
        log(f"gadget {g} {sym}: took in {q:g} shares the user bought at {e:.2f} ({x['trade_id']})")
    _tell(f"{gadgets.title(g, lib)} now trades the {q_new:g} {sym} you bought: its sell rules sell all "
          f"{tr['qty']:g} shares, never below the average cost {tr['entry']:.2f} + the Oath's lock")
    return tr


def _shrink(tr: dict, sold: int):
    """Part of an item's position was sold (an off-hours limit filled partly): take the shares off its newest
    layers first."""
    tr["qty"] -= sold
    left = sold
    for lay in reversed(tr.get("layers") or []):
        take = min(lay["qty"], left)
        lay["qty"] -= take
        left -= take
        if not left:
            break


def _add_layer(broker, log, g: str, lib: dict, sym: str, tr: dict, px: float, cfg: dict, L: int,
               ph: str = "regular", cache: dict | None = None):
    """Scaling in: buy one more layer (1/L of the full size) into an item's open trade. The trade's entry becomes
    the average cost, the trail keeps running from the peak since the first buy, and the layer is its own journal trade."""
    from dreadfox import raid, wards
    try:
        if wards.blocking():
            log(f"gadget {g} {sym}: add skipped, a ward blocks buys")
            return
    except Exception:
        pass
    cache = {} if cache is None else cache
    want, _ = _want(g, sym, L, cfg, cache)
    dollars, cut = _budget(sym, want, px, cache)       # whole shares within the room
    qty = _size(broker, dollars, px, ph)
    if qty >= 1:
        qty, mcut = _afford(broker, sym, qty, px)
        cut = mcut or cut
    if qty < 1:
        if cut:
            log(f"gadget {g} {sym}: add skipped, {cut}: no whole share fits")
        return
    try:
        qty, fill, oid = _order(broker, "buy", sym, qty,
                                f"gadget {g} {gadgets.title(g, lib)}: add layer {len(tr['layers']) + 1}", ph, px)
        if qty < 1:
            log(f"gadget {g} {sym}: add fired but the {ph} limit order did not fill")
            return
        tid = raid.record_open(sym, qty, fill, "none", oid,
                               rationale=f"gadget:{g} {gadgets.title(g, lib)} layer {len(tr['layers']) + 1}")
        _spent(sym, qty * fill, cache)
        tr["layers"].append({"trade_id": tid, "qty": qty, "entry": fill, "bar": tr.get("bars", 0)})
        tot = sum(x["qty"] for x in tr["layers"])
        tr["entry"] = sum(x["qty"] * x["entry"] for x in tr["layers"]) / tot
        tr["qty"], tr["peak"] = tot, max(tr.get("peak", fill), fill)
        _tell(f"{gadgets.title(g, lib)} added {qty} {sym} at {fill:.2f} (buy {len(tr['layers'])} of {L}; "
              f"average {tr['entry']:.2f})")
        log(f"gadget {g} {sym}: added layer {len(tr['layers'])} ({qty} at {fill:.2f})")
    except Exception as e:
        log(f"gadget {g} {sym}: add refused: {e}")


# ---------------- what the Fox must know about his gadgets at work ----------------

def _guard_hand_over(g: str, sym: str, by: str):
    """An item's open trade is closed by the item's own sell rules: only the user may hand it to the Fox."""
    if by == "user":
        return
    tr = (_load().get(gadgets.key(g, sym)) or {}).get("trade")
    if tr:
        raise ValueError(gadgets.open_trade_words(g, sym, tr, "taken over"))


def release(g: str, sym: str, why: str = "", by: str = "fox") -> dict | None:
    """Hand an item's open trade over to the Fox: the item watcher stops managing those shares (no exits by the
    item's rules any more); the Fox manages them like his own holdings. Only the user may (an open item trade is
    closed by the item's own sell rules). Returns the released trade, or None."""
    _guard_hand_over(g, sym, by)
    with _locked():
        st = _load()
        k = gadgets.key(g, sym)
        tr = (st.get(k) or {}).get("trade")
        if not tr:
            return None
        st[k].pop("trade", None)
        st[k].pop("pending_exit", None)
        st[k]["released"] = sorted(set(st[k].get("released", [])) |      # the Fox's now: no item takes them back
                                   {x.get("trade_id") for x in tr.get("layers") or [tr]})
        _save(st)
    game.append("gadget_released", gadget=g, symbol=sym.upper(), qty=tr["qty"], entry=tr["entry"], why=why, by=by)
    return tr


def takeover(g: str, sym: str, why: str = "", by: str = "fox") -> str:
    """Recall the item from the ticker (if deployed) and release its open trade to the Fox (the user only, while
    the item has an open trade)."""
    _guard_hand_over(g, sym, by)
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
