"""Virtual trailing orders that THIS app manages: trailing BUYS at every hour (Robinhood's API has no working
trailing buy), and trailing stops (sells) outside regular hours (in regular hours a sell becomes a real Robinhood
trailing stop).

Robinhood's own stop and trailing-stop orders only work in the regular session (9:30-16:00 ET). Outside it
(pre-market, after-hours, the overnight 24 Hour Market) a virtual trail is kept here instead:
  - every 10 s the runner reads the live 24-hour price;
  - a SELL trail remembers the highest price since it was set and fires when the price falls trail_pct below it;
    a BUY trail remembers the lowest price and fires when the price rebounds trail_pct above it;
  - when it fires it sends a LIMIT order with robin_stocks for the current session (overnight: the 24 Hour Market,
    pre/after-hours: extended hours, regular: regular hours): at the bid/ask midpoint, walked toward the bid (sell)
    or the ask (buy) until it fills. Every broker guard, ward and the Oath (sells never below cost) still apply;
    buys are at most half the per-order cap overnight.
  - at the regular open a SELL trail is handed over to a real Robinhood trailing stop at the same stop level (it
    then works even if this PC is off); at 16:00 ET the runner cancels that order and takes the trail back.
    BUY trails stay virtual at all hours.
It protects only while this PC is on and online.

  .venv/bin/python -m rh_individual.broker vtrail-sell SYM QTY PCT "why"
  .venv/bin/python -m rh_individual.broker vtrail-buy SYM QTY PCT "why"
  .venv/bin/python -m rh_individual.broker vtrails            (list)
  .venv/bin/python -m rh_individual.broker vtrail-cancel ID "why"
  .venv/bin/python -m rh_individual.vtrail run                (the runner: dreadfox-vtrail.service)
"""
import json
import sys
import time
import uuid
from datetime import datetime, timezone

from rh_individual import broker as b

STATE = b.HERE.parent / "dreadfox" / "state" / "vtrails.json"
INTERVAL_S = 10
HIST_MAX = 1440                                             # 4 hours of 10-second checks
CHART_BARS = 144                                            # the app's chart context: 12 trading hours of 5-min bars
MAX_ATTEMPTS = 5                                            # Robinhood rejects a fired order: retry, at most this often
RETRY_AFTER_S = 300                                         # ... and at least this long apart


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


import contextlib
import fcntl


@contextlib.contextmanager
def _locked():
    """One writer at a time: the runner, the Fox's commands and the app (2026-11-29: a new order written while the
    runner was mid-pass was overwritten by the runner's older copy and lost)."""
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE.with_suffix(".lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def load() -> list:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return []


def save(items: list):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1))
    tmp.replace(STATE)


def active(items: list | None = None) -> list:
    """Trails the runner still has work on (incl. fired ones whose limit order hasn't filled yet)."""
    return [v for v in (items if items is not None else load())
            if v["status"] in ("active", "handed_over") or (v["status"] == "triggered" and not v.get("filled"))]


def level(v: dict) -> float:
    """The price that fires it: anchor x (1 - pct) for a sell, anchor x (1 + pct) for a buy."""
    p = v["trail_pct"] / 100
    return v["anchor"] * (1 - p) if v["side"] == "sell" else v["anchor"] * (1 + p)


def create(side: str, symbol: str, qty: int, trail_pct: float, reason: str = "", by: str = "fox") -> dict:
    """Set a virtual trail now (checked by the guards as if it fired at today's price)."""
    symbol, qty, trail_pct = symbol.upper(), int(qty), float(trail_pct)
    if side not in ("sell", "buy") or not 0.1 <= trail_pct <= 50:
        raise b.GuardError("trail: side sell|buy and a trail between 0.1% and 50%")
    px = b.price(symbol)
    b._guard(symbol, side, qty, px)
    held_in = sum(v["qty"] for v in active() if v["symbol"] == symbol and v["side"] == "sell")
    if side == "sell" and qty + held_in > b.positions().get(symbol, 0):
        raise b.GuardError(f"{symbol}: {held_in} shares already have a trailing sell; only "
                           f"{b.positions().get(symbol, 0) - held_in:g} left")
    v = {"id": "VT-" + uuid.uuid4().hex[:6], "symbol": symbol, "side": side, "qty": qty, "trail_pct": trail_pct,
         "anchor": px, "status": "active", "created": _now(), "by": by, "reason": reason, "checks": 0}
    v["level"] = round(level(v), 4)
    if side == "sell":
        cost = b.avg_cost(symbol)
        if cost and v["level"] < cost and b.limits().get("iron_purse"):
            v["note"] = f"fires below cost {cost:.2f} now: the Oath holds the sale until a fill at or above cost"
    with _locked():
        items = load()
        items.append(v)
        save(items)
    b.journal("VTRAIL_SET", **{k: v[k] for k in ("id", "symbol", "side", "qty", "trail_pct", "anchor", "level")},
              reason=reason, by=by)
    return v


def cancel(vid: str, reason: str = "") -> dict:
    with _locked():
        items = load()
        v = next((x for x in items if x["id"] == vid), None)
        fired = v is not None and v["status"] == "triggered" and not v.get("filled")
        if not v or (v["status"] not in ("active", "handed_over") and not fired):
            raise b.GuardError(f"no active virtual trail {vid}")
        rh_order = (v.get("rh_order") if v["status"] == "handed_over"
                    else (v.get("result") or {}).get("order_id") if fired else None)
        v.update(status="cancelled", ended=_now(), end_reason=reason)
        save(items)
    if rh_order:
        b.cancel(rh_order, f"virtual trail {vid} cancelled: {reason}")
    b.journal("VTRAIL_CANCELLED", id=vid, symbol=v["symbol"], reason=reason)
    return v


# ---------------- the runner ----------------

def _fire(v: dict, ph: str, q: dict) -> dict:
    """Send the limit order for a triggered trail in the current session; returns the broker's result."""
    sym, qty = v["symbol"], v["qty"]
    why = f"virtual trailing {v['side']} {v['trail_pct']}% ({v['id']}) fired: {v.get('reason', '')}"
    if ph == "overnight":                               # e.g. BITO: "untradable for 24 hour trading"
        try:
            b._all_day_ok(sym)
        except b.GuardError:
            raise b.GuardError(f"{sym} does not trade in Robinhood's overnight session; waiting for pre-market")
    if v["side"] == "sell":
        b._guard(sym, "sell", qty, q["bid"])
        floor = b.oath_floor(sym)                       # cost + the Oath's minimum lock (never at cost)
        if floor and q["mid"] < floor:
            raise b.GuardError(f"Oath of the Iron Purse: {sym} mid {q['mid']:.2f} is under the floor {floor:.2f} "
                               "(cost + the minimum lock); waiting")
        if ph != "regular" and q["spread_pct"] > b.overnight_cfg()["max_spread_pct"]:
            raise b.GuardError(f"{sym} spread {q['spread_pct']}% is too wide outside regular hours; waiting for a "
                               "tighter market")
        return b._walk("sell", sym, qty, q, None, why, floor=floor, hours=b.HOURS[ph])
    lim = b._guard(sym, "buy", qty, q["ask"])
    if ph == "overnight":
        cap = lim["max_dollars_per_order"] * b.overnight_cfg()["size_pct"] / 100
        if qty * q["ask"] > cap:
            raise b.GuardError(f"overnight buy over the half-size cap {cap:.2f} USD")
    if q["spread_pct"] > b.overnight_cfg()["max_spread_pct"] and ph != "regular":
        raise b.GuardError(f"{sym} spread {q['spread_pct']}% too wide; waiting")
    return b._walk("buy", sym, qty, q, None, why, hours=b.HOURS[ph])


def _refresh_bars(v: dict, every_s: int = 300):
    """Recent 5-minute closes (regular, extended and overnight sessions) for the app's mini chart."""
    if time.time() - v.get("bars_at", 0) < every_s:
        return
    from robin_stocks.robinhood.helper import request_get
    try:
        d = request_get(f"https://api.robinhood.com/marketdata/historicals/{v['symbol']}/?bounds=24_5"
                        "&interval=5minute&span=day", "regular") or {}
        rows = [[int(datetime.fromisoformat(h["begins_at"].replace("Z", "+00:00")).timestamp()),
                 round(float(h["close_price"]), 4)] for h in d.get("historicals") or [] if h.get("close_price")]
        v["bars"], v["bars_at"] = rows[-CHART_BARS:], int(time.time())
    except Exception:
        v["bars_at"] = int(time.time())                      # try again in 5 minutes


def _notify(text: str):
    try:
        from dreadfox import chat
        chat.append("system", text, note=True)
    except Exception:
        pass


def _on_filled(v: dict):
    """A virtual trailing order filled: tell the user and wake the Fox (an event run) so he can use the freed
    margin / new position: a full reassessment (whole plan, all holdings, entries, pending plans). If another
    run is going, this one waits for it (run_fox.sh: one run at a time)."""
    _notify(f"🛡 {v['symbol']}: virtual trailing {v['side']} {v['id']} FILLED ({v['qty']} shares).")
    b.journal("VTRAIL_FILLED", id=v["id"], symbol=v["symbol"], side=v["side"], qty=v["qty"])
    if not v.get("wake_fox", True):
        return
    try:                                                    # the Fox must see the margin after the fill
        from dreadfox import wards
        wards.live_status()
    except Exception:
        pass
    import subprocess
    trig = b.HERE.parent / "dreadfox" / "state" / f"trigger-{v['id']}.json"
    trig.parent.mkdir(parents=True, exist_ok=True)
    trig.write_text(json.dumps([{"type": "vtrail_filled", "symbol": v["symbol"], "side": v["side"], "qty": v["qty"],
                                 "id": v["id"], "reason": v.get("reason", ""),
                                 "note": "a virtual trailing order filled: FULL reassessment, see 'Woken by a fill' "
                                         "in your instructions"}]))
    subprocess.run(["systemd-run", "--user", "--collect", f"--unit=dreadfox-event-{v['id'].lower()}",
                    f"--working-directory={b.HERE.parent}", "--property=TimeoutStartSec=45min",
                    str(b.HERE.parent / "dreadfox" / "run_fox.sh"), "event", str(trig)], check=False)


def handover(v: dict) -> dict:
    """Regular open: a sell trail becomes a real Robinhood trailing stop at the same stop level."""
    px = b.price(v["symbol"])
    lvl = level(v)
    pct = round(max(0.1, (1 - lvl / px) * 100), 2) if px > lvl else v["trail_pct"]
    res = b.place_trailing_stop(v["symbol"], v["qty"], pct, f"hand-over of virtual trail {v['id']} at the open")
    oid = (res or {}).get("id")
    if not oid and not (res or {}).get("dry_run"):
        raise b.GuardError(f"Robinhood returned no order for the hand-over: {json.dumps(res)[:200] if res else 'none'}")
    v.update(status="handed_over", rh_order=oid, handed_at=_now(), handed_pct=pct,
             handed_amount=b.trail_amount(px, pct))
    return v


def _keep_virtual(v: dict, why: str):
    """The hand-over failed (e.g. Robinhood refused the stop): the trail stays with this app for the regular
    session too, priced like any fired trail (a limit at the mid, walked to the bid)."""
    v.update(status="active", stay_virtual=why[:300], rh_order=None)
    v["waiting"] = f"kept virtual today: Robinhood refused the trailing stop ({why[:160]})"
    _notify(f"⚠ {v['symbol']}: Robinhood refused the trailing stop for virtual trail {v['id']} ({why[:160]}). "
            "This app keeps trailing it during regular hours instead (it protects only while this PC is on).")


def take_back(v: dict) -> dict:
    """After the regular close: cancel the Robinhood trailing stop (if still open) and trail virtually again."""
    oid = v.get("rh_order")
    st = b.order_status(oid).get("state") if oid else None
    if st == "filled":
        v.update(status="filled", ended=_now(), end_reason="the Robinhood trailing stop filled in regular hours")
        return v
    if oid and st in b.OPEN_STATES:
        b.cancel(oid, f"after-hours: virtual trail {v['id']} takes over again")
    v.update(status="active", anchor=b.price(v["symbol"]), rh_order=None, taken_back_at=_now())
    v["level"] = round(level(v), 4)
    return v


def reconcile_holdings(items: list, held: dict) -> list:
    """Pure: trailing SELLS must match shares still held. All gone: cancelled; fewer: cut to the whole shares left
    (several trails on one ticker share them, oldest first). Returns [(kind, id, text)]; changes items in place."""
    events, left = [], {}
    for v in sorted(items, key=lambda x: x.get("created", "")):
        if v.get("side") != "sell" or v.get("status") not in ("active", "handed_over"):
            continue
        sym = v["symbol"]
        avail = left.setdefault(sym, int(float(held.get(sym, 0) or 0)))
        if avail <= 0:
            v.update(status="cancelled", ended=_now(),
                     end_reason="auto-cancelled: the shares are no longer held (sold elsewhere)")
            events.append(("auto_cancelled", v["id"], f"{sym}: no shares left to sell"))
        elif v["qty"] > avail:
            events.append(("reduced", v["id"], f"{sym}: {v['qty']} -> {avail} (only {avail} whole shares left)"))
            v["qty"] = avail
            left[sym] = 0
        else:
            left[sym] = avail - v["qty"]
    return events


def rejection(res: dict | None) -> str | None:
    """Why Robinhood refused a fired order (no order was placed), or None when an order exists (or a dry run)."""
    res = res or {}
    inner = res.get("result") or {}
    if res.get("order_id") or res.get("state") == "filled" or inner.get("dry_run"):
        return None
    if any(st.get("order_id") for st in res.get("steps") or []):
        return None
    msg = inner.get("detail") or "; ".join(str(m) for m in inner.get("non_field_errors") or []) or \
        (json.dumps(inner)[:200] if inner else "no order id returned")
    return str(msg)[:300]


def _retry_or_fail(v: dict, why: str) -> tuple:
    """A fired order did not become a working order: the trail goes back to watching and fires again after
    RETRY_AFTER_S (if the price is still past the level), up to MAX_ATTEMPTS; then it stops and tells the user."""
    n = v.get("attempts", 0) + 1
    v.update(status="active", attempts=n, last_reject=why, result=None)
    if n >= MAX_ATTEMPTS:
        v.update(status="failed", ended=_now(), end_reason=f"Robinhood rejected the order {n} times: {why}")
        v.pop("retry_at", None)
        _notify(f"⚠ {v['symbol']}: the virtual trailing {v['side']} {v['id']} stopped after {n} rejected orders "
                f"({why}). Nothing was sold or bought; place it again or handle it by hand.")
        return ("failed", v["id"], why)
    v["retry_at"] = time.time() + RETRY_AFTER_S
    v["waiting"] = f"Robinhood rejected the order ({why}); retry {n + 1}/{MAX_ATTEMPTS} in {RETRY_AFTER_S // 60} min"
    if n == 1:
        _notify(f"⚠ {v['symbol']}: Robinhood rejected the {v['side']} order from virtual trail {v['id']} ({why}). "
                f"It retries up to {MAX_ATTEMPTS} times, {RETRY_AFTER_S // 60} min apart, while the price is past "
                "the trigger.")
    return ("rejected", v["id"], why)


def step(now_phase: str | None = None) -> list:
    """One pass over the active trails; returns what happened (for logs/tests)."""
    ph = now_phase or b.phase()
    items, events = load(), []
    if any(v.get("side") == "sell" and v.get("status") in ("active", "handed_over") for v in items):
        try:                                            # are the shares behind each trailing sell still there?
            for kind, vid, text in reconcile_holdings(items, b.positions()):
                v = next(x for x in items if x["id"] == vid)
                if kind == "auto_cancelled" and v.get("rh_order"):
                    try:
                        b.cancel(v["rh_order"], f"virtual trail {vid} auto-cancelled: shares no longer held")
                    except Exception:
                        pass
                b.journal("VTRAIL_" + kind.upper(), id=vid, symbol=v["symbol"], detail=text)
                _notify(f"🛡 {text}: the virtual trailing sell {vid} was "
                        + ("cancelled automatically." if kind == "auto_cancelled" else "cut to the shares still held."))
                events.append((kind, vid, text))
        except Exception as e:                          # a failed holdings read never cancels anything
            events.append(("error", "holdings", f"{type(e).__name__}: {e}"))
    for v in items:
        if v["status"] not in ("active", "handed_over", "triggered") or v.get("filled"):
            continue                                    # (a fired order is followed until it fills or ends)
        try:
            if v["status"] == "triggered":                  # fired: follow its limit order until it fills
                oid = (v.get("result") or {}).get("order_id")
                if v.get("filled"):
                    continue
                if not oid:                                 # fired, but Robinhood never took the order
                    why = rejection(v.get("result"))
                    if why:
                        b.journal("VTRAIL_REJECTED", id=v["id"], symbol=v["symbol"], detail=why)
                        events.append(_retry_or_fail(v, why))
                    continue
                st = b.order_status(oid).get("state")
                if st == "filled":
                    v["filled"] = _now()
                    events.append(("filled", v["id"]))
                    _on_filled(v)
                elif st in ("rejected", "failed"):         # taken, then refused: an attempt
                    b.journal("VTRAIL_REJECTED", id=v["id"], symbol=v["symbol"], detail=f"order {oid} {st}")
                    events.append(_retry_or_fail(v, f"order {st}"))
                elif st == "cancelled":                     # cancelled (e.g. by hand in the app): trail again
                    v.update(status="active", anchor=b.price(v["symbol"]), result=None)
                    v["level"] = round(level(v), 4)
                    events.append(("reset", v["id"], st))
                continue
            if v["status"] == "handed_over" and not v.get("rh_order") and ph == "regular":
                _keep_virtual(v, "the hand-over left no Robinhood order")   # e.g. 2026-12-01 WPM (0.1% refused)
                events.append(("kept_virtual", v["id"]))
                continue
            if v["status"] == "handed_over":
                if ph == "regular" and v.get("rh_order"):     # the Robinhood trailing stop may fill any time
                    if b.order_status(v["rh_order"]).get("state") == "filled":
                        v.update(status="triggered", fired_at=_now(), filled=_now(),
                                 result={"order_id": v["rh_order"], "state": "filled"})
                        events.append(("filled", v["id"]))
                        _on_filled(v)
                    continue
                if ph != "regular":
                    take_back(v)
                    events.append(("taken_back", v["id"]))
                continue
            if ph == "closed":
                continue                                    # no market to trade in (e.g. weekend before Sunday 8pm ET)
            if ph != "regular":
                v.pop("stay_virtual", None)                 # a new regular session tries the hand-over again
            if (ph == "regular" and v["side"] == "sell" and not b.limits().get("vtrail_regular_virtual")
                    and not v.get("stay_virtual")):
                try:
                    handover(v)
                except Exception as e:                      # refused: keep trailing here, don't retry every 10 s
                    b.journal("VTRAIL_HANDOVER_FAILED", id=v["id"], symbol=v["symbol"], detail=str(e)[:300])
                    _keep_virtual(v, str(e))
                    events.append(("kept_virtual", v["id"], str(e)))
                    continue
                events.append(("handed_over", v["id"]))
                _notify(f"🛡 {v['symbol']}: the virtual trailing stop {v['id']} is now a Robinhood trailing stop "
                        f"({v['handed_pct']}%) for the regular session.")
                continue
            _refresh_bars(v)
            q = b.quote(v["symbol"])
            px = b.price(v["symbol"])
            v["checks"] = v.get("checks", 0) + 1
            v["last_price"], v["last_check"] = px, _now()
            if v["side"] == "sell":
                v["anchor"] = max(v["anchor"], px)
                hit = px <= level(v)
            else:
                v["anchor"] = min(v["anchor"], px)
                hit = px >= level(v)
            v["level"] = round(level(v), 4)
            hist = v.setdefault("hist", [])                 # [unix s, price, stop level, anchor] for the app's chart
            hist.append([int(time.time()), round(px, 4), v["level"], round(v["anchor"], 4)])
            del hist[:-HIST_MAX]
            if not hit:
                v.pop("waiting", None)                      # not triggered now: no stale "held" reason
                v.pop("retry_at", None)                     # (a later trigger fires right away)
                continue
            if v.get("retry_at", 0) > time.time():          # after a rejected order: wait before the next try
                continue
            try:
                res = _fire(v, ph, q)
            except b.GuardError as e:
                v["waiting"] = str(e)
                events.append(("blocked", v["id"], str(e)))
                continue
            why = rejection(res)
            if why:                                         # Robinhood refused it: no order is working
                b.journal("VTRAIL_REJECTED", id=v["id"], symbol=v["symbol"], side=v["side"], qty=v["qty"],
                          price=px, phase=ph, detail=why)
                events.append(_retry_or_fail(v, why))
                continue
            v.update(status="triggered", fired_at=_now(), fired_price=px, result=res)
            v.pop("waiting", None)
            v.pop("retry_at", None)
            if (res or {}).get("state") == "filled":
                v["filled"] = _now()
                _on_filled(v)
            b.journal("VTRAIL_FIRED", id=v["id"], symbol=v["symbol"], side=v["side"], qty=v["qty"], price=px,
                      level=v["level"], phase=ph)
            events.append(("fired", v["id"]))
            _notify(f"🛡 {v['symbol']}: virtual trailing {v['side']} {v['id']} fired at {px:,.2f} (level "
                    f"{v['level']:,.2f}); limit order sent for {v['qty']} shares ({ph} session).")
        except Exception as e:                              # one bad ticker never stops the others
            v["waiting"] = str(e)                           # the current reason it can't act (shown in the app)
            events.append(("error", v["id"], f"{type(e).__name__}: {e}"))
    _merge_save(items)
    return events


def _merge_save(processed: list):
    """Write the runner's pass back WITHOUT losing what others changed meanwhile: orders created during the pass are
    kept, and an order cancelled meanwhile stays cancelled."""
    with _locked():
        fresh = {v["id"]: v for v in load()}
        done = {v["id"] for v in processed}
        out = []
        for v in processed:
            f = fresh.get(v["id"])
            if f is not None and f.get("status") == "cancelled" and v.get("status") != "cancelled":
                out.append(f)                                  # cancelled by the Fox/user during the pass
            elif f is None and v.get("status") in ("active", "handed_over"):
                continue                                       # removed meanwhile
            else:
                out.append(v)
        out += [f for k, f in fresh.items() if k not in done]  # created during the pass
        save(out)


def run():
    while True:
        try:
            if active() and not b.KILL_SWITCH.exists():
                for e in step():
                    print(datetime.now().strftime("%H:%M:%S"), *e, flush=True)
        except Exception as e:
            print("runner error:", type(e).__name__, e, flush=True)
        time.sleep(INTERVAL_S if active() else 60)


if __name__ == "__main__":
    if sys.argv[1:2] == ["run"]:
        run()
    elif sys.argv[1:2] == ["step"]:
        print(step())
    else:
        print(__doc__)
