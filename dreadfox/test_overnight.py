"""The overnight session's broker commands, with Robinhood mocked (nothing is ever sent)."""
import json
import pytest

import rh_individual.broker as b


@pytest.fixture
def rh(monkeypatch, tmp_path):
    sent, cancelled, journal = [], [], []
    state = {"live": False, "fills_at_step": None, "step": -1, "quote": {"bid_price": "99.0", "ask_price": "99.8"},
             "cost": 90.0, "held": {"ABC": 10}}
    monkeypatch.setenv("DREADFOX_SESSION", "overnight")
    monkeypatch.setattr(b, "login", lambda: None)
    monkeypatch.setattr(b, "limits", lambda: {"live": state["live"], "account_number": "X", "allowlist": ["ABC"],
                                              "max_dollars_per_order": 400, "iron_purse": True, "sell_scope": "any"})
    monkeypatch.setattr(b, "journal", lambda ev, **d: journal.append((ev, d)))
    monkeypatch.setattr(b, "positions", lambda: state["held"])
    monkeypatch.setattr(b, "avg_cost", lambda s: state["cost"])
    cfg = {"size_pct": 50, "max_spread_pct": 1.0, "walk_steps": 2, "wait_s": 3, "vtrail_default_pct": 1.0,
           "allow_direct_limits": True}                            # these tests check the order mechanics
    state["cfg"] = cfg
    monkeypatch.setattr(b, "overnight_cfg", lambda: cfg)
    monkeypatch.setattr(b.time, "sleep", lambda s: None)
    monkeypatch.setattr(b, "KILL_SWITCH", tmp_path / "KILL")
    monkeypatch.setattr(b, "HERE", tmp_path / "rh")
    monkeypatch.setattr(b, "_quote_24_5", lambda s: state["quote"])
    monkeypatch.setattr(b.rh, "get_instruments_by_symbols", lambda s: [{"all_day_tradability": "tradable"}])

    import inspect
    from robin_stocks.robinhood import orders as real
    sig = inspect.signature(real.order)

    def order(sym, qty, side, **kw):
        sig.bind(sym, qty, side, **kw)                             # the real signature must accept the call
        state["step"] += 1
        sent.append({"side": side, "sym": sym, "qty": qty, "px": kw["limitPrice"], **kw})
        return {"id": f"o{state['step']}", "state": "queued"}
    monkeypatch.setattr(b.rh, "order", order)
    monkeypatch.setattr(b, "order_status", lambda oid: {"state": "filled" if state["fills_at_step"] is not None
                                                         and oid == f"o{state['fills_at_step']}" else "queued"})
    monkeypatch.setattr(b, "cancel", lambda oid, reason="": cancelled.append(oid))
    from dreadfox import wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    return {"sent": sent, "cancelled": cancelled, "journal": journal, "state": state}


def test_only_in_the_overnight_session(rh, monkeypatch):
    monkeypatch.setenv("DREADFOX_SESSION", "preclose")
    with pytest.raises(b.GuardError, match="only for the overnight session"):
        b.overnight_buy("ABC", 1)


def test_market_orders_are_refused_outside_regular_hours(rh, monkeypatch):
    monkeypatch.setenv("DREADFOX_SESSION", "chat")                # e.g. a chat run, which sets no session
    monkeypatch.setattr(b, "regular_hours_now", lambda: False)
    with pytest.raises(b.GuardError, match="only for regular hours"):
        b.buy_market("ABC", 1)
    with pytest.raises(b.GuardError, match="only for regular hours"):
        b.exit_market("ABC", 1)


def test_half_size_cap_and_wide_spread(rh):
    with pytest.raises(b.GuardError, match=r"overnight cap \$200.00"):
        b.overnight_buy("ABC", 3)                     # 3 x 99.8 > 50% of $400
    rh["state"]["quote"] = {"bid_price": "95", "ask_price": "99"}
    with pytest.raises(b.GuardError, match="wider than 1.0%"):
        b.overnight_buy("ABC", 1)


def test_dry_run_places_a_limit_at_the_midpoint_overnight(rh):
    out = b.overnight_buy("ABC", 2, reason="dip")
    assert rh["sent"] == []                                       # dry run: nothing sent
    ev, d = rh["journal"][-1]
    assert ev == "DRY_RUN" and d["limit_price"] == 99.4 and d["action"] == "overnight_buy"
    assert out["steps"][0]["price"] == 99.4


def test_live_walk_reprices_toward_the_ask_until_filled(rh):
    rh["state"].update(live=True, fills_at_step=1)
    out = b.overnight_buy("ABC", 2, reason="dip")
    assert [s["px"] for s in rh["sent"]] == [99.4, 99.6]           # mid, then halfway to the ask
    assert all(s["market_hours"] == "all_day_hours" and s["extendedHours"] for s in rh["sent"])
    assert rh["cancelled"] == ["o0"] and out["state"] == "filled"


def test_sell_walk_never_goes_below_cost(rh):
    rh["state"].update(live=True, cost=98.8)                         # floor = 98.8 x 1.005 = 99.294
    out = b.overnight_sell("ABC", 5, reason="take profit")
    assert [s["px"] for s in rh["sent"]] == [99.4, 99.29, 99.29]   # mid -> toward the bid, never under cost + lock
    assert out["state"] == "queued"                                # the last step stays working


def test_oath_refuses_a_sell_below_cost(rh):
    rh["state"]["cost"] = 120.0
    with pytest.raises(b.GuardError, match="Oath of the Iron Purse"):
        b.overnight_sell("ABC", 5)


def test_a_stale_quote_is_refused(monkeypatch):
    monkeypatch.setattr(b, "login", lambda: None)
    monkeypatch.setattr(b, "_quote_24_5", lambda s: {"bid_price": "1", "ask_price": "1.01",
                                                     "venue_bid_time": "2026-11-27T22:00:00.169830761Z"})
    with pytest.raises(b.GuardError, match="min old"):
        b.quote("ABC")


def test_no_stop_or_trailing_orders_overnight(rh, monkeypatch):
    monkeypatch.setattr(b, "regular_hours_now", lambda: True)          # (outside hours trail/scale-out go virtual)
    for call in (lambda: b.place_stop("ABC", 1, 90), lambda: b.switch_to_trailing("ABC", 1, 5),
                 lambda: b.scale_out("ABC", 1, 5), lambda: b.raise_stop("ABC", 95), lambda: b.limit_sell("ABC", 1, 120)):
        with pytest.raises(b.GuardError, match="overnight"):
            call()


def test_price_uses_the_overnight_trade_outside_regular_hours(monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setattr(b, "login", lambda: None)
    monkeypatch.setattr(b, "regular_hours_now", lambda: False)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    monkeypatch.setattr(b, "_quote_24_5", lambda s: {"last_non_reg_trade_price": "670.51",
                                                     "venue_last_non_reg_trade_time": now})
    monkeypatch.setattr(b.rh, "get_latest_price", lambda *a, **k: ["645.76"])
    assert b.price("MU") == 670.51
    monkeypatch.setattr(b, "regular_hours_now", lambda: True)
    assert b.price("MU") == 645.76


# ---------------- virtual trailing orders ----------------

@pytest.fixture
def vt(rh, monkeypatch, tmp_path):
    from rh_individual import vtrail
    monkeypatch.setattr(vtrail, "STATE", tmp_path / "vtrails.json")
    monkeypatch.setattr(vtrail, "_notify", lambda t: rh["journal"].append(("NOTE", t)))
    monkeypatch.setattr(vtrail, "_on_filled", lambda v: rh["journal"].append(("WAKE", v["id"])))   # never a real run
    px = {"v": 100.0}
    monkeypatch.setattr(b, "price", lambda s: px["v"])
    monkeypatch.setattr(b, "quote", lambda s, max_age_s=300: {"bid": px["v"] - 0.05, "ask": px["v"] + 0.05,
                                                              "mid": px["v"], "spread_pct": 0.1})
    rh["state"]["live"] = True
    rh["state"]["cost"] = 90.0
    return vtrail, px


def test_phase_by_the_clock():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    assert b.phase(datetime(2026, 11, 29, 20, 30, tzinfo=et)) == "overnight"      # Sunday night
    assert b.phase(datetime(2026, 11, 29, 19, 0, tzinfo=et)) == "closed"          # Sunday before 8 pm
    assert b.phase(datetime(2026, 11, 30, 8, 0, tzinfo=et)) == "extended"
    assert b.phase(datetime(2026, 11, 30, 10, 0, tzinfo=et)) == "regular"
    assert b.phase(datetime(2026, 11, 30, 17, 0, tzinfo=et)) == "extended"
    assert b.phase(datetime(2026, 12, 4, 21, 0, tzinfo=et)) == "closed"           # Friday night


def test_virtual_sell_trails_the_high_and_fires_a_limit(vt, rh):
    vtrail, px = vt
    v = vtrail.create("sell", "ABC", 5, 5.0, "lock gains")
    assert v["anchor"] == 100 and v["level"] == 95
    px["v"] = 110.0
    vtrail.step("overnight")
    assert vtrail.load()[0]["anchor"] == 110 and vtrail.load()[0]["level"] == 104.5 and not rh["sent"]
    px["v"] = 104.0                                                   # 5% under the high: fires
    rh["state"]["fills_at_step"] = 0
    ev = vtrail.step("overnight")
    assert ("fired", v["id"]) in ev and vtrail.load()[0]["status"] == "triggered"
    s0 = rh["sent"][0]
    assert s0["side"] == "sell" and s0["px"] == 104.0 and s0["market_hours"] == "all_day_hours"
    assert ("WAKE", v["id"]) in rh["journal"]                          # the fill wakes the Fox


def test_virtual_sell_waits_below_cost(vt, rh):
    vtrail, px = vt
    vtrail.create("sell", "ABC", 5, 5.0)
    rh["state"]["cost"] = 99.0
    px["v"] = 94.0
    ev = vtrail.step("extended")
    assert ev[0][0] == "blocked" and "Oath" in ev[0][2] and vtrail.load()[0]["status"] == "active"


def test_virtual_buy_fires_on_the_rebound_with_extended_hours(vt, rh):
    vtrail, px = vt
    v = vtrail.create("buy", "ABC", 1, 3.0, "buy the turn")
    px["v"] = 90.0
    vtrail.step("extended")
    assert vtrail.load()[0]["anchor"] == 90
    px["v"] = 93.0                                                    # +3.3% off the low
    rh["state"]["fills_at_step"] = 0
    assert ("fired", v["id"]) in vtrail.step("extended")
    assert rh["sent"][0]["side"] == "buy" and rh["sent"][0]["market_hours"] == "extended_hours"


def test_sell_trail_is_handed_over_at_the_open_and_taken_back_after(vt, rh, monkeypatch):
    vtrail, px = vt
    placed = []
    monkeypatch.setattr(b, "place_trailing_stop", lambda s, q, p, r="": placed.append(p) or {"id": "T1"})
    v = vtrail.create("sell", "ABC", 5, 5.0)
    px["v"] = 120.0
    vtrail.step("overnight")                                          # high 120 -> level 114
    px["v"] = 118.0
    vtrail.step("regular")
    w = vtrail.load()[0]
    assert w["status"] == "handed_over" and w["rh_order"] == "T1" and placed == [3.39]   # same 114 level from 118
    vtrail.step("extended")
    w = vtrail.load()[0]
    assert w["status"] == "active" and w["anchor"] == 118 and rh["cancelled"] == ["T1"]


def test_outside_regular_hours_trail_commands_become_virtual(vt, rh, monkeypatch):
    vtrail, px = vt
    monkeypatch.setattr(b, "regular_hours_now", lambda: False)
    monkeypatch.setenv("DREADFOX_SESSION", "premarket")
    v = b.switch_to_trailing("ABC", 3, 4.0, "goal reached")
    assert v["id"].startswith("VT-") and v["side"] == "sell" and v["qty"] == 3
    with pytest.raises(b.GuardError, match="already have a trailing sell"):
        vtrail.create("sell", "ABC", 8, 4.0)                          # 3 + 8 > 10 held


def test_rotation_sells_only_what_is_needed():
    from dreadfox.raid import rotation_qty
    c = {"sector_weights": {"rotation_max_pct": 50}, "brink_ward": {"block_pct": 10}}
    r = rotation_qty(14, 670.0, 1000.0, 0.0, 0.3, c)               # 1000 USD of room: 2 shares
    assert r["qty"] == 2 and "fund" in r["why"]
    r = rotation_qty(14, 670.0, 0.0, 400.0, 0.3, c)                # margin: 400 / (0.3 x 670) = 2
    assert r["qty"] == 2 and "margin" in r["why"]
    r = rotation_qty(14, 670.0, 50000.0, 0.0, 0.3, c)              # never more than half
    assert r["qty"] == 7 and "capped at 7 of 14" in r["why"]
    assert rotation_qty(14, 670.0, 0.0, 0.0, 0.3, c)["qty"] == 0    # nothing needed: keep it all


def test_a_fill_wakes_a_full_fox_run(monkeypatch, tmp_path):
    from rh_individual import vtrail
    calls, notes = [], []
    monkeypatch.setattr(b, "HERE", tmp_path / "rh")
    monkeypatch.setattr(b, "journal", lambda *a, **k: None)
    monkeypatch.setattr(vtrail, "_notify", notes.append)
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: calls.append(cmd))
    vtrail._on_filled({"id": "VT-abc123", "symbol": "MU", "side": "sell", "qty": 7, "reason": "rotate"})
    assert calls and calls[0][0] == "systemd-run" and calls[0][-3:-1] == [str(tmp_path / "dreadfox" / "run_fox.sh"), "event"]
    trig = json.loads(open(calls[0][-1]).read())
    assert trig[0]["type"] == "vtrail_filled" and "FULL reassessment" in trig[0]["note"]
    assert "FILLED" in notes[0]


def test_a_handed_over_stop_that_fills_in_regular_hours_wakes_the_fox(vt, rh, monkeypatch):
    vtrail, px = vt
    monkeypatch.setattr(b, "place_trailing_stop", lambda s, q, p, r="": {"id": "T9"})
    vtrail.create("sell", "ABC", 5, 5.0)
    vtrail.step("regular")                                            # handed over
    monkeypatch.setattr(b, "order_status", lambda oid: {"state": "filled"})
    ev = vtrail.step("regular")
    assert ev[0][0] == "filled" and ("WAKE", vtrail.load()[0]["id"]) in rh["journal"]


def test_outside_regular_hours_only_virtual_trailing_orders(rh, monkeypatch):
    rh["state"]["cfg"]["allow_direct_limits"] = False                 # the user's rule
    monkeypatch.setattr(b, "regular_hours_now", lambda: False)
    for call in (lambda: b.overnight_buy("ABC", 1), lambda: b.overnight_sell("ABC", 1)):
        with pytest.raises(b.GuardError, match="use a virtual trailing order"):
            call()
    monkeypatch.setenv("DREADFOX_SESSION", "premarket")
    with pytest.raises(b.GuardError, match="use a virtual trailing order"):
        b.limit_sell("ABC", 1, 120, extended=True)
    assert b._pct_reason(["dip", "buy"]) == (1.0, "dip buy") and b._pct_reason(["2.5", "x"]) == (2.5, "x")


def test_an_order_created_during_the_runners_pass_is_not_lost(vt, rh, monkeypatch):
    vtrail, px = vt
    first = vtrail.create("sell", "ABC", 2, 5.0)
    made = {}
    real_quote = b.quote

    def quote_and_meanwhile(sym, max_age_s=300):        # the Fox acts while the runner is mid-pass
        if not made:
            made["new"] = vtrail.create("sell", "ABC", 3, 1.5, "replacement")
            vtrail.cancel(first["id"], "replaced")
        return real_quote(sym, max_age_s)
    monkeypatch.setattr(b, "quote", quote_and_meanwhile)
    vtrail.step("overnight")
    by_id = {v["id"]: v for v in vtrail.load()}
    assert made["new"]["id"] in by_id and by_id[made["new"]["id"]]["status"] == "active"   # not overwritten
    assert by_id[first["id"]]["status"] == "cancelled"                                    # the cancel holds


def test_cancelling_a_fired_order_also_cancels_its_working_limit(vt, rh):
    vtrail, px = vt
    v = vtrail.create("buy", "ABC", 1, 1.0)
    px["v"] = 102.0                                                   # rebounds past the trigger: fires
    vtrail.step("overnight")                                          # never fills (the mock leaves it queued)
    w = vtrail.load()[0]
    assert w["status"] == "triggered" and not w.get("filled")
    oid = w["result"]["order_id"]
    vtrail.cancel(v["id"], "user")
    assert vtrail.load()[0]["status"] == "cancelled" and oid in rh["cancelled"]


def test_trailing_sells_follow_the_shares_still_held():
    from rh_individual.vtrail import reconcile_holdings
    items = [{"id": "A", "symbol": "MU", "side": "sell", "qty": 3, "status": "active", "created": "1"},
             {"id": "B", "symbol": "MU", "side": "sell", "qty": 4, "status": "active", "created": "2"},
             {"id": "C", "symbol": "SPCX", "side": "sell", "qty": 6, "status": "handed_over", "created": "1"},
             {"id": "D", "symbol": "NXE", "side": "buy", "qty": 10, "status": "active", "created": "1"}]
    ev = reconcile_holdings(items, {"MU": 5.0})                        # sold 2 MU by hand; all SPCX gone
    by = {v["id"]: v for v in items}
    assert by["A"]["qty"] == 3 and by["A"]["status"] == "active"     # the oldest keeps its shares
    assert by["B"]["qty"] == 2                                       # cut to what is left
    assert by["C"]["status"] == "cancelled"                          # nothing left to sell
    assert by["D"]["status"] == "active" and by["D"]["qty"] == 10    # buys are not touched
    assert {e[0] for e in ev} == {"reduced", "auto_cancelled"}


def test_the_runner_cancels_a_sell_whose_shares_were_sold(vt, rh):
    vtrail, px = vt
    v = vtrail.create("sell", "ABC", 5, 5.0)
    rh["state"]["held"] = {}                                          # the user sold them in the Robinhood app
    ev = vtrail.step("overnight")
    assert ("auto_cancelled", v["id"]) == ev[0][:2] and vtrail.load()[0]["status"] == "cancelled"


def test_a_fired_order_is_followed_until_it_fills(vt, rh, monkeypatch):
    vtrail, px = vt
    v = vtrail.create("buy", "ABC", 1, 1.0)
    px["v"] = 102.0
    vtrail.step("overnight")                                          # fires; the limit stays working
    assert vtrail.load()[0]["status"] == "triggered"
    monkeypatch.setattr(b, "order_status", lambda oid: {"state": "filled"})
    ev = vtrail.step("overnight")                                     # the next pass sees the fill
    assert ("filled", v["id"]) in ev and vtrail.load()[0].get("filled")
    assert ("WAKE", v["id"]) in rh["journal"]


def test_trailing_buys_stay_virtual_in_the_regular_session(vt, rh, monkeypatch):
    vtrail, px = vt
    handed = []
    monkeypatch.setattr(b, "place_trailing_stop", lambda *a, **k: handed.append(a) or {"id": "T1"})
    v = vtrail.create("buy", "ABC", 1, 1.0)
    s_ = vtrail.create("sell", "ABC", 2, 5.0)
    vtrail.step("regular")
    by = {x["id"]: x for x in vtrail.load()}
    assert by[v["id"]]["status"] == "active"                          # the buy is never handed to Robinhood
    assert by[s_["id"]]["status"] == "handed_over" and len(handed) == 1  # the sell is (a real trailing stop)
    px["v"] = 102.0
    rh["state"]["fills_at_step"] = 0
    vtrail.step("regular")
    assert rh["sent"][-1]["side"] == "buy" and rh["sent"][-1]["market_hours"] == "regular_hours"


def test_a_stop_on_shares_not_held_points_to_vtrail_buy(rh, monkeypatch):
    monkeypatch.setattr(b, "regular_hours_now", lambda: True)
    monkeypatch.setenv("DREADFOX_SESSION", "preclose")
    monkeypatch.setattr(b, "price", lambda s: 7.4)
    rh["state"]["held"] = {}
    with pytest.raises(b.GuardError, match="vtrail-buy"):
        b.place_stop("ABC", 10, 7.5, "dip buy")


def test_tonights_nxe_sale_would_now_wait(vt, rh, monkeypatch):
    """NXE: cost 7.44, after-hours bid 7.36 / ask 7.60. The walk ended at 7.44 (= cost, zero gain)."""
    vtrail, px = vt
    rh["state"].update(live=True, cost=7.44, held={"ABC": 10})
    quote = {"bid": 7.36, "ask": 7.60, "mid": 7.48, "spread_pct": 3.2}
    monkeypatch.setattr(b, "quote", lambda s, max_age_s=300: quote)
    with pytest.raises(b.GuardError, match="too wide outside regular hours"):
        vtrail._fire({"id": "VT-x", "symbol": "ABC", "side": "sell", "qty": 10, "trail_pct": 1.0}, "extended", quote)
    quote.update(bid=7.47, ask=7.49, mid=7.48, spread_pct=0.27)        # a tight market
    rh["state"]["fills_at_step"] = 2
    vtrail._fire({"id": "VT-x", "symbol": "ABC", "side": "sell", "qty": 10, "trail_pct": 1.0}, "extended", quote)
    assert min(s["px"] for s in rh["sent"]) >= 7.48                  # never at cost: cost + 0.5% = 7.4772 -> 7.48


def _reject_orders(monkeypatch, rh):
    def order(sym, qty, side, **kw):                               # what Robinhood answered for BITO overnight
        rh["sent"].append({"side": side, "sym": sym, "qty": qty, "px": kw["limitPrice"]})
        return {"non_field_errors": ["Invalid all day trading order (reason: instrument is untradable for 24 hour "
                                     "trading)."]}
    monkeypatch.setattr(b.rh, "order", order)


def test_a_rejected_order_is_retried_a_few_times_then_the_trail_stops(vt, rh, monkeypatch):
    vtrail, px = vt
    _reject_orders(monkeypatch, rh)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(vtrail.time, "time", lambda: clock["t"])
    v = vtrail.create("sell", "ABC", 5, 5.0, "lock gains")
    px["v"] = 94.0                                                    # past the trigger
    ev = vtrail.step("extended")
    t = vtrail.load()[0]
    assert ev[0][0] == "rejected" and t["status"] == "active" and t["attempts"] == 1   # no fake "order working"
    assert "untradable" in t["waiting"] and len(rh["sent"]) == 1
    vtrail.step("extended")                                           # within the back-off: no new order
    assert len(rh["sent"]) == 1
    for _ in range(vtrail.MAX_ATTEMPTS):
        clock["t"] += vtrail.RETRY_AFTER_S + 1
        vtrail.step("extended")
    t = vtrail.load()[0]
    assert len(rh["sent"]) == vtrail.MAX_ATTEMPTS and t["status"] == "failed"
    assert any("stopped after" in n[1] for n in rh["journal"] if n[0] == "NOTE")


def test_a_ticker_that_cant_trade_overnight_waits_for_pre_market(vt, rh, monkeypatch):
    vtrail, px = vt
    monkeypatch.setattr(b.rh, "get_instruments_by_symbols", lambda s: [{"all_day_tradability": "untradable"}])
    v = vtrail.create("sell", "ABC", 5, 5.0, "lock gains")
    px["v"] = 94.0
    ev = vtrail.step("overnight")
    t = vtrail.load()[0]
    assert ev[0][0] == "blocked" and "pre-market" in t["waiting"] and not rh["sent"] and not t.get("attempts")


def test_a_trail_stuck_as_fired_without_an_order_trails_again(vt, rh):
    vtrail, px = vt
    v = vtrail.create("sell", "ABC", 5, 5.0, "lock gains")
    items = vtrail.load()
    items[0].update(status="triggered", fired_price=94.0, result={"symbol": "ABC", "steps": [
        {"price": 94.0, "order_id": None}], "result": {"non_field_errors": ["untradable for 24 hour trading"]}})
    vtrail.save(items)
    ev = vtrail.step("extended")
    t = vtrail.load()[0]
    assert ev[0][0] == "rejected" and t["status"] == "active" and t["attempts"] == 1


def test_trailing_stops_go_to_robinhood_as_an_exact_dollar_trail(rh, monkeypatch):
    # 2026-12-01: percent pegs must be whole numbers ("Trailing peg must be an integer"); dollars keep the width
    assert b.trail_amount(720.34, 1.34) == 9.65 and b.trail_amount(107.2, 0.61) == 0.65 and b.trail_amount(1, 0.1) == 0.01
    from robin_stocks.robinhood import orders as rh_orders
    sent = []
    monkeypatch.setattr(rh_orders, "order_trailing_stop",
                        lambda sym, q, side, amt, trailType=None, **k: sent.append((amt, trailType)) or {"id": "T9"})
    monkeypatch.setattr(b, "price", lambda s: 100.0)
    monkeypatch.setattr(b, "regular_hours_now", lambda: True)
    monkeypatch.setenv("DREADFOX_SESSION", "open")
    rh["state"]["live"] = True
    assert b.place_trailing_stop("ABC", 2, 2.78)["id"] == "T9" and sent == [(2.78, "amount")]


def test_a_refused_trailing_stop_raises_and_puts_the_old_stop_back(rh, monkeypatch):
    from robin_stocks.robinhood import orders as rh_orders
    monkeypatch.setattr(rh_orders, "order_trailing_stop",
                        lambda *a, **k: {"trailing_peg": ["Trailing peg must be an integer."]})
    monkeypatch.setattr(b, "price", lambda s: 100.0)
    monkeypatch.setattr(b, "regular_hours_now", lambda: True)
    monkeypatch.setattr(b, "open_trailing_orders", lambda s: [])
    monkeypatch.setattr(b, "open_stop_orders", lambda s: [{"id": "S1", "quantity": "10", "stop_price": "92.0"}])
    monkeypatch.setattr(b, "_cancel_stops", lambda s: ["S1"])
    restored = []
    monkeypatch.setattr(b, "place_stop", lambda s, q, sp, r="": restored.append((s, q, sp)))
    monkeypatch.setenv("DREADFOX_SESSION", "open")
    rh["state"]["live"] = True
    with pytest.raises(b.GuardError, match="refused"):
        b.scale_out("ABC", 3, 2.5, "trim")
    assert restored == [("ABC", 10, 92.0)]                             # the shares never stay unprotected


def test_a_refused_hand_over_keeps_the_trail_virtual_for_the_day(vt, rh, monkeypatch):
    vtrail, px = vt
    calls = []

    def refuse(s, q, p, r=""):
        calls.append(p)
        raise b.GuardError("Robinhood refused the 1% trailing stop")
    monkeypatch.setattr(b, "place_trailing_stop", refuse)
    monkeypatch.setattr(vtrail, "_refresh_bars", lambda v, every_s=300: None)   # no network in tests
    v = vtrail.create("sell", "ABC", 5, 5.0)
    ev = vtrail.step("regular")
    w = vtrail.load()[0]
    assert ev[0][0] == "kept_virtual" and w["status"] == "active" and w["stay_virtual"]
    vtrail.step("regular")
    assert len(calls) == 1                                            # no new hand-over every 10 s
    vtrail.step("extended")
    assert "stay_virtual" not in vtrail.load()[0]                     # the next open tries the hand-over again
    vtrail.step("regular")
    assert len(calls) == 2
    px["v"] = 94.0                                                    # and it still fires, here, in regular hours
    vtrail.step("regular")
    assert vtrail.load()[0]["status"] == "triggered" and rh["sent"][-1]["market_hours"] == "regular_hours"


def test_a_trail_marked_handed_over_without_an_order_trails_here_again(vt, rh, monkeypatch):
    vtrail, px = vt
    monkeypatch.setattr(vtrail, "_refresh_bars", lambda v, every_s=300: None)
    v = vtrail.create("sell", "ABC", 1, 5.0)
    items = vtrail.load()
    items[0].update(status="handed_over", rh_order=None, handed_pct=0.1)     # the stuck WPM trail
    vtrail.save(items)
    ev = vtrail.step("regular")
    assert ev[0][0] == "kept_virtual" and vtrail.load()[0]["status"] == "active"
