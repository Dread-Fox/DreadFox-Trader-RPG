"""Account wards run by the watcher every poll (no AI):

  Brink Ward     margin-call guard. cushion = equity - sum(maintenance_ratio x position value).
                 cushion < block_pct of equity: no new buys + alert.
                 cushion < sell_pct: sell positions IN GAIN (biggest gain first, by trailing stop) until the
                 cushion is back at block_pct: the Fox's own shares first, the user's only when his can't do it.
  Daily loss     equity down >= pct_of_hp since the day's first poll: no new buys today + alert.
  Windfall       exposure was over the ceiling (or no room) and now has room for a real order:
                 wake the Fox so rising prices are put to work.
State in state/wards.json; the broker refuses buys while a ward blocks them.
"""
import json
import math
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from dreadfox import game

ET = ZoneInfo("America/New_York")
STATE_F = game.STATE / "wards.json"
RATIOS = game.STATE / "margin_ratios.json"


def maintenance_ratios(rh, symbols: list) -> dict:
    """Robinhood's maintenance ratio per symbol (cached a day)."""
    cache = json.loads(RATIOS.read_text()) if RATIOS.exists() else {}
    today = datetime.now(ET).date().isoformat()
    need = [s for s in symbols if cache.get(s, {}).get("d") != today]
    for s in need:
        try:
            ins = rh.get_instruments_by_symbols(s)[0]
            cache[s] = {"r": float(ins.get("maintenance_ratio") or 1.0), "d": today}
        except Exception:
            cache.setdefault(s, {"r": 1.0, "d": ""})              # unknown: assume fully required
    game.STATE.mkdir(exist_ok=True)
    RATIOS.write_text(json.dumps(cache))
    return {s: cache[s]["r"] for s in symbols if s in cache}


def cushion(cash: float, positions: dict, prices: dict, ratios: dict) -> dict:
    """Pure: equity, maintenance requirement and cushion (positions {sym: {qty}})."""
    value = {s: float(p["qty"]) * prices.get(s, 0.0) for s, p in positions.items()}
    equity = cash + sum(value.values())
    req = sum(ratios.get(s, 1.0) * v for s, v in value.items())
    cush = equity - req
    return {"equity": round(equity, 2), "requirement": round(req, 2), "cushion": round(cush, 2),
            "cushion_pct": round(cush / equity * 100, 2) if equity > 0 else -100.0,
            "invested": round(sum(value.values()), 2), "borrowed": round(max(0.0, -cash), 2)}


def brink_level(c: dict, cush_pct: float) -> str:
    b = c.get("brink_ward", {})
    if not b.get("enabled", True):
        return "off"
    if cush_pct < b.get("sell_pct", 3.0):
        return "danger"
    if cush_pct < b.get("block_pct", 10.0):
        return "warning"
    return "ok"


def sell_plan(c: dict, cu: dict, positions: dict, prices: dict, ratios: dict, committed: dict,
              protected: frozenset | set = frozenset(), fox_qty: dict | None = None) -> list:
    """Pure: which gains to sell (whole shares) to lift the cushion back to block_pct.
    Selling V of a position lowers the requirement by ratio x V (equity unchanged, loan repaid).
    Whose shares (the user's rule, 2026-12-02): the Fox's own shares first (fox_qty: {SYM: shares the Fox bought};
    None = every share counts as his); the user's shares only when the Fox's cannot restore the cushion, rows
    marked "user". Hunter's Patience overrides the ward (the user's rule, 2026-11-30): `protected` winners (strong
    uptrend) are not sold for the cushion. Last resort, when no unprotected gain is left: a small slice
    (last_resort_step_pct of the position, at least 1 share) of the LARGEST position in profit, the Fox's before the
    user's, one slice per check."""
    bw = c.get("brink_ward", {})
    target = bw.get("block_pct", 10.0) / 100 * cu["equity"]
    need = target - cu["cushion"]
    if need <= 0:
        return []
    min_gain = c.get("iron_purse", {}).get("min_lock_pct", 0.5)
    patience_wins = not bw.get("overrides_patience", False)
    gains = {"fox": [], "user": []}
    for s, p in positions.items():
        px, cost = prices.get(s, 0.0), float(p.get("avg_cost") or 0)
        free = math.floor(float(p["qty"])) - int(committed.get(s, 0))
        if px <= 0 or cost <= 0 or free < 1 or (px / cost - 1) * 100 < min_gain:
            continue
        fox = free if fox_qty is None else min(free, math.floor(float(fox_qty.get(s, 0))))
        for who, n in (("fox", fox), ("user", free - fox)):
            if n >= 1:
                gains[who].append((n * (px - cost), s, px, n))
    out = []
    for who in ("fox", "user"):
        for _, s, px, free in sorted(gains[who], reverse=True):
            if patience_wins and s in protected:
                continue
            r = max(ratios.get(s, 0.3), 0.05)
            qty = min(free, math.ceil(need / (r * px)))
            out.append({"symbol": s, "qty": qty, "price": px, **({"user": True} if who == "user" else {})})
            need -= qty * px * r
            if need <= 0:
                return out
    if need > 0 and patience_wins and not out:                 # only protected winners left: a small slice
        for who in ("fox", "user"):
            largest = max(((free * px, s, px, free) for _, s, px, free in gains[who]), default=None)
            if largest:
                _, s, px, free = largest
                step = float(bw.get("last_resort_step_pct", 10.0))
                out.append({"symbol": s, "qty": max(1, min(free, math.floor(free * step / 100))), "price": px,
                            "last_resort": True, **({"user": True} if who == "user" else {})})
                break
    return out


def _load() -> dict:
    return json.loads(STATE_F.read_text()) if STATE_F.exists() else {}


def live_status(a: dict | None = None) -> dict:
    """Brink Ward from Robinhood right now (positions, cash, live prices): used whenever the stored reading is
    older than 2 minutes, after a fill, and by the app's live poller (which passes the account it just read).
    Writes state/wards.json."""
    import rh_individual.broker as broker
    a = a or broker.live_account()
    positions = {p["symbol"]: {"qty": p["qty"], "avg_cost": p["avg_cost"]} for p in a["positions"]}
    prices = {p["symbol"]: p["price"] for p in a["positions"]}
    ratios = maintenance_ratios(broker.rh, sorted(positions))
    cu = cushion(a["cash"], positions, prices, ratios)
    st = _load()
    prev = st.get("brink")
    level = brink_level(game.cfg(), cu["cushion_pct"])
    st.update({"t": time.time(), "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cushion": cu,
               "brink": level, "source": "Robinhood live"})
    STATE_F.write_text(json.dumps(st, indent=1))
    if prev in ("warning", "danger") and level == "ok":
        try:
            from dreadfox import notify
            notify.send("Brink Ward", f"cushion restored: {cu['cushion_pct']}% of equity.", "default", "white_check_mark")
        except Exception:
            pass
    return st


def blocking() -> str | None:
    """Reason new buys are blocked right now (read by the broker guard), or None."""
    st = _load()
    if st and time.time() - st.get("t", 0) > 120:              # stale: read it again from Robinhood
        try:
            st = live_status()
        except Exception:
            pass
    if not st or time.time() - st.get("t", 0) > 15 * 60:
        return None                                           # stale: the watcher isn't running
    if st.get("brink") in ("warning", "danger"):
        return f"Brink Ward: margin cushion {st['cushion']['cushion_pct']}% of equity is below " \
               f"{game.cfg().get('brink_ward', {}).get('block_pct', 10)}%"
    if st.get("day_halt") == datetime.now(ET).date().isoformat() and \
            game.cfg().get("daily_loss_limit", {}).get("enabled", True):          # the Daily Loss Ward spell
        return f"daily loss limit hit ({st.get('day_change_pct')}% today): no new buys until tomorrow"
    return None


def _locked(fn):
    """One ward evaluation at a time across processes (app + watcher), so an alert is sent once."""
    def wrap(*a, **k):
        import fcntl
        game.STATE.mkdir(exist_ok=True)
        with open(game.STATE / "wards.lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            return fn(*a, **k)
    return wrap


@_locked
def status_from_account(rh=None, max_age_min: float = 10) -> dict:
    """Brink Ward status from the latest account snapshot (state/account.json) when the watcher isn't
    polling (nights, weekends, holidays): read-only, never sells. Alerts once when the level changes."""
    st = _load()
    if st and time.time() - st.get("t", 0) < max_age_min * 60:
        return st
    acct = json.loads(game.ACCOUNT.read_text())
    positions = {p["symbol"]: {"qty": p["qty"], "avg_cost": p["avg_cost"]} for p in acct["positions"]}
    prices = {p["symbol"]: float(p["price"]) for p in acct["positions"]}
    if rh is None:
        import rh_individual.broker as broker
        broker.login()
        rh = broker.rh
    ratios = maintenance_ratios(rh, sorted(positions))
    cu = cushion(float(acct["cash"]), positions, prices, ratios)
    level = brink_level(game.cfg(), cu["cushion_pct"])
    if level != st.get("brink") and level in ("warning", "danger"):
        from dreadfox import notify
        notify.send("Brink Ward", f"margin cushion ${cu['cushion']:,.0f} ({cu['cushion_pct']}% of equity "
                                  f"${cu['equity']:,.0f}); borrowed ${cu['borrowed']:,.0f}. New buys blocked"
                                  + ("; gains will be sold when the market opens if they can be." if level == "danger"
                                     else "."), "urgent" if level == "danger" else "high", "rotating_light")
        st["brink_alert_t"] = time.time()
    st.update({"t": time.time(), "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cushion": cu,
               "brink": level, "source": f"account snapshot {acct.get('ts', '')[:16]}"})
    STATE_F.write_text(json.dumps(st, indent=1))
    return st


@_locked
def run(broker, cash: float, positions: dict, quotes: dict, log=print) -> list:
    """Called by the watcher each poll. Returns triggers (windfall) for the Fox."""
    from dreadfox import notify
    c = game.cfg()
    st = _load()
    prices = {s: q["price"] for s, q in quotes.items()}
    ratios = maintenance_ratios(broker.rh, sorted(positions))
    cu = cushion(cash, positions, prices, ratios)
    level = brink_level(c, cu["cushion_pct"])
    now = time.time()
    today = datetime.now(ET).date().isoformat()
    out = []
    # --- Brink Ward ---
    if level != st.get("brink") or (level != "ok" and now - st.get("brink_alert_t", 0) > 3600):
        if level in ("warning", "danger"):
            notify.send("Brink Ward", f"margin cushion ${cu['cushion']:,.0f} ({cu['cushion_pct']}% of equity "
                                      f"${cu['equity']:,.0f}); borrowed ${cu['borrowed']:,.0f}. "
                                      + ("Selling gains to restore it." if level == "danger" else "New buys blocked."),
                        "urgent" if level == "danger" else "high", "rotating_light")
            st["brink_alert_t"] = now
        elif st.get("brink") in ("warning", "danger"):
            notify.send("Brink Ward", f"cushion restored: {cu['cushion_pct']}% of equity.", "default", "white_check_mark")
    if level == "danger" and now - st.get("brink_sell_t", 0) > 10 * 60:
        committed = {}
        for o in broker.open_orders():
            if o.get("side") == "sell":
                s_ = broker._symbol(o["instrument"])
                committed[s_] = committed.get(s_, 0) + int(float(o["quantity"]))
        protected = set()
        if c.get("patience", {}).get("enabled"):                 # Hunter's Patience: strong uptrends are protected
            try:
                from dreadfox import indicators
                th = indicators.health_for(sorted(positions), live=prices)
                protected = {k for k, v in th.items() if v and v.get("trend") in ("up", "strong_up")}
            except Exception as e:
                log(f"brink ward: trend check failed ({e}); nothing counts as protected this time")
        try:                                                     # whose shares: the Fox's journal
            from dreadfox import acquired
            lots = acquired.fox_lots()
            fox_qty = {s_: sum(acquired.acquisition(s_, p_["qty"], lots)["fox"].values()) for s_, p_ in positions.items()}
        except Exception as e:
            log(f"brink ward: cannot tell the Fox's shares from yours ({e}); yours are not sold this time")
            fox_qty = {s_: 0.0 for s_ in positions}
            fox_only = True
        else:
            fox_only = False
        for row in sell_plan(c, cu, positions, prices, ratios, committed, protected, fox_qty):
            if row.get("user") and fox_only:
                continue
            try:
                why = ("Brink Ward (last resort, a small slice of the largest winner)" if row.get("last_resort")
                       else "Brink Ward: restore the margin cushion") + (" (your shares: the Fox's could not cover it)"
                                                                         if row.get("user") else "")
                with broker.selling_as("ward"):           # a margin rescue may sell item shares too
                    broker.scale_out(row["symbol"], row["qty"], "auto", why)
                log(f"brink ward: selling {row['qty']} {row['symbol']} by trailing stop"
                    + (" (last resort)" if row.get("last_resort") else ""))
                notify.send("Brink Ward", f"selling {row['qty']} {'of YOUR ' if row.get('user') else ''}"
                            f"{row['symbol']} (in gain) by trailing stop to "
                            "restore the margin cushion" + (": only protected winners were left, so a small slice "
                            "of the largest" if row.get("last_resort") else "") + (": the Fox's own shares could not "
                            "restore it" if row.get("user") else "") + ".", "high", "rotating_light")
            except Exception as e:
                log(f"brink ward: {row['symbol']} not sold: {e}")
        st["brink_sell_t"] = now
    # --- daily loss limit ---
    if st.get("day") != today:
        st.update({"day": today, "day_start_equity": cu["equity"], "day_halt": None, "windfall_room": None})
    start = st.get("day_start_equity") or cu["equity"]
    change = (cu["equity"] / start - 1) * 100 if start > 0 else 0.0
    dl = c.get("daily_loss_limit", {})
    if dl.get("enabled", True) and dl.get("pct_of_hp") and change <= -dl["pct_of_hp"] and st.get("day_halt") != today:
        st["day_halt"] = today
        notify.send("Daily loss limit", f"equity is {change:.1f}% today (limit {dl['pct_of_hp']}%): no new buys "
                                        "until tomorrow; exits and stops still work.", "high", "warning")
    # --- Windfall ---
    ceiling = cu["equity"] * c.get("exposure", {}).get("max_total_invested_pct", 100) / 100
    room = ceiling - cu["invested"]
    wf = c.get("windfall", {})
    min_room = wf.get("min_room_dollars", 150)
    had_room = st.get("windfall_room")
    if wf.get("enabled", True) and level == "ok" and st.get("day_halt") != today and room >= min_room \
            and had_room is not None and had_room < min_room:    # room OPENED (not just present at start)
        out.append({"kind": "windfall", "symbol": "ACCOUNT",
                    "detail": f"room under the {c['exposure']['max_total_invested_pct']:.0f}% ceiling opened: "
                              f"${room:,.0f} (equity ${cu['equity']:,.0f})"})
    st["windfall_room"] = round(room, 2)
    st.update({"t": now, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cushion": cu,
               "brink": level, "day_change_pct": round(change, 2), "room": round(room, 2), "source": "live"})
    STATE_F.write_text(json.dumps(st, indent=1))
    return out
