"""Brink Ward, daily-loss and Twilight Exit logic (pure parts)."""
from datetime import datetime
from zoneinfo import ZoneInfo

from dreadfox import game, twilight, wards

C = game.cfg()
C = {**C, "brink_ward": {**C.get("brink_ward", {}), "enabled": True}}   # the ward as built, whatever the live switch


def test_cushion_matches_your_account_shape():
    pos = {"MU": {"qty": 14, "avg_cost": 641.4}, "SPCX": {"qty": 13, "avg_cost": 132.64}}
    cu = wards.cushion(-7865.73, pos, {"MU": 645.66, "SPCX": 132.63}, {"MU": 0.30, "SPCX": 0.30})
    assert cu["equity"] == round(-7865.73 + 14 * 645.66 + 13 * 132.63, 2)
    assert cu["requirement"] == round(0.30 * (14 * 645.66 + 13 * 132.63), 2)
    assert cu["borrowed"] == 7865.73


def test_brink_levels():
    assert wards.brink_level(C, 25) == "ok"
    assert wards.brink_level(C, 9.9) == "warning"
    assert wards.brink_level(C, 2.0) == "danger"


def test_sell_plan_sells_biggest_gains_only_until_restored():
    pos = {"A": {"qty": 10, "avg_cost": 100}, "B": {"qty": 10, "avg_cost": 100}, "L": {"qty": 10, "avg_cost": 100}}
    prices = {"A": 130.0, "B": 110.0, "L": 90.0}                 # L is at a loss: never sold
    ratios = {"A": 0.3, "B": 0.3, "L": 0.3}
    cu = wards.cushion(-2000, pos, prices, ratios)              # equity 1300, req 990, cushion 310 (23.8%)
    assert wards.sell_plan(C, cu, pos, prices, ratios, {}) == []
    cu = wards.cushion(-2600, pos, prices, ratios)              # equity 700, cushion -290
    plan = wards.sell_plan(C, cu, pos, prices, ratios, {})
    assert plan and plan[0]["symbol"] == "A" and all(r["symbol"] != "L" for r in plan)
    freed = sum(r["qty"] * prices[r["symbol"]] * 0.3 for r in plan)
    assert freed >= 0.10 * cu["equity"] - cu["cushion"]


def test_sell_plan_skips_committed_shares():
    pos = {"A": {"qty": 10, "avg_cost": 100}}
    cu = wards.cushion(-1200, pos, {"A": 130.0}, {"A": 0.3})
    assert wards.sell_plan(C, cu, pos, {"A": 130.0}, {"A": 0.3}, {"A": 10}) == []


MT = ZoneInfo("America/Denver")
LE = C["leveraged_exit"]


def test_twilight_phases():
    assert twilight.phase(datetime(2026, 11, 30, 13, 0, tzinfo=MT), LE) == "none"
    assert twilight.phase(datetime(2026, 11, 30, 14, 30, tzinfo=MT), LE) == "stage"
    assert twilight.phase(datetime(2026, 11, 30, 17, 55, tzinfo=MT), LE) == "sweep"
    assert twilight.phase(datetime(2026, 11, 30, 18, 5, tzinfo=MT), LE) == "none"
    assert twilight.phase(datetime(2026, 11, 28, 15, 0, tzinfo=MT), LE) == "none"    # Saturday


def test_twilight_ladder_and_floor():
    assert twilight.ladder(31.62, 33.20, 30.0) == [32.41, 33.2, 33.99]
    assert twilight.ladder(31.62, 33.20, 33.0) == [33.0, 33.2, 33.99]                # never below cost
    assert twilight.split(10) == [4, 3, 3] and twilight.split(2) == [1, 1]


def test_twilight_applies_to_leveraged_without_24h():
    assert twilight.applies("AGQ", C) and twilight.applies("SQQQ", C)
    assert not twilight.applies("MU", C) and not twilight.applies("SLV", C)


def test_no_daily_halt_without_a_day_record(tmp_path, monkeypatch):
    import json, time
    monkeypatch.setattr(wards, "STATE_F", tmp_path / "wards.json")
    (tmp_path / "wards.json").write_text(json.dumps({"t": time.time(), "brink": "ok", "cushion": {"cushion_pct": 20}}))
    assert wards.blocking() is None                      # no day / day_halt keys: not halted


def test_a_stale_brink_reading_is_refreshed_from_robinhood(tmp_path, monkeypatch):
    import json as _j
    import time as _t
    monkeypatch.setattr(wards, "STATE_F", tmp_path / "wards.json")
    (tmp_path / "wards.json").write_text(_j.dumps({"t": _t.time() - 300, "brink": "warning",
                                                   "cushion": {"cushion_pct": 5.91}}))
    calls = []

    def live():
        calls.append(1)
        st = {"t": _t.time(), "brink": "ok", "cushion": {"cushion_pct": 45.0}}
        (tmp_path / "wards.json").write_text(_j.dumps(st))
        return st
    monkeypatch.setattr(wards, "live_status", live)
    assert wards.blocking() is None and calls                       # the old 5.91% no longer blocks


def test_hunters_patience_overrides_the_brink_ward():
    c = {"brink_ward": {"block_pct": 10, "overrides_patience": False, "last_resort_step_pct": 10},
         "iron_purse": {"min_lock_pct": 0.5}}
    cu = {"equity": 4000.0, "cushion": 80.0}                           # needs 320 more cushion
    pos = {"MU": {"qty": 8, "avg_cost": 650}, "NVDA": {"qty": 30, "avg_cost": 140}, "SPCX": {"qty": 10, "avg_cost": 100}}
    px = {"MU": 700.0, "NVDA": 150.0, "SPCX": 104.0}
    ratios = {"MU": 0.3, "NVDA": 0.3, "SPCX": 0.3}
    rows = wards.sell_plan(c, cu, pos, px, ratios, {}, protected={"MU", "NVDA"})
    assert [r["symbol"] for r in rows] == ["SPCX"]                     # protected winners are left alone
    rows = wards.sell_plan(c, cu, pos, px, ratios, {}, protected={"MU", "NVDA", "SPCX"})
    assert rows == [{"symbol": "MU", "qty": 1, "price": 700.0, "last_resort": True}]   # largest by value; 10%, min 1
    c["brink_ward"]["overrides_patience"] = True                       # the old behaviour, if switched back
    assert wards.sell_plan(c, cu, pos, px, ratios, {}, protected={"MU", "NVDA"})[0]["symbol"] == "MU"   # biggest gain


def test_sell_plan_sells_the_foxs_shares_before_the_users():
    pos = {"MU": {"qty": 11, "avg_cost": 100}, "FOX": {"qty": 10, "avg_cost": 100}}
    prices = {"MU": 150.0, "FOX": 110.0}                         # the user's MU has the bigger gain
    ratios = {"MU": 0.3, "FOX": 0.3}
    fox = {"FOX": 10}                                            # the Fox's journal: only FOX is his
    cu = wards.cushion(-2200, pos, prices, ratios)               # a little short: the Fox's FOX covers it
    plan = wards.sell_plan(C, cu, pos, prices, ratios, {}, fox_qty=fox)
    assert [r["symbol"] for r in plan] == ["FOX"] and not plan[0].get("user")
    cu = wards.cushion(-2700, pos, prices, ratios)               # deeper: FOX is not enough, then the user's MU
    plan = wards.sell_plan(C, cu, pos, prices, ratios, {}, fox_qty=fox)
    assert [(r["symbol"], bool(r.get("user"))) for r in plan] == [("FOX", False), ("MU", True)]
    assert plan[0]["qty"] == 10                                  # every share of the Fox's went first
    split = {"MU": {"qty": 11, "avg_cost": 100}}                  # one position, both owners: his 2 shares first
    cu = wards.cushion(-1500, split, prices, ratios)
    plan = wards.sell_plan(C, cu, split, prices, ratios, {}, fox_qty={"MU": 2})
    assert plan[0] == {"symbol": "MU", "qty": 2, "price": 150.0} and plan[1]["user"]
