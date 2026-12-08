"""Enchanted items' buys stay inside the War Council's sector budgets and the exposure ceiling, in whole shares."""
from datetime import datetime, timedelta, timezone

import pytest

from dreadfox import gadget_exec, gadgets, game
from dreadfox.test_gadgets import FakeBroker, bars_from, sandbox  # noqa: F401  (sandbox is a fixture)

REAL_BUDGET = gadget_exec._budget        # the sandbox fixture switches the limit off; these tests put it back


def _council(monkeypatch, room: dict, cap_room: float):
    monkeypatch.setattr(game, "asset_info", lambda sym, c=None: {"sector": {"ABC": "Tech", "XYZ": "Tech",
                                                                             "OIL": "Oil"}[sym]})
    monkeypatch.setattr(gadget_exec, "_council", lambda cache: cache.setdefault(
        "council", {"room": dict(room), "cap_room": cap_room}))


def test_budget_cuts_to_the_smaller_room(monkeypatch):
    _council(monkeypatch, {"Tech": 250.0, "Oil": 1000.0}, 600.0)
    assert gadget_exec._budget("ABC", 500, 100, {}) == (250.0, "War Council: Tech budget has $250 left")
    assert gadget_exec._budget("OIL", 800, 100, {})[1] == "exposure ceiling has $600 left"
    assert gadget_exec._budget("OIL", 300, 100, {}) == (300, None)
    _council(monkeypatch, {"Tech": -5000.0}, 600.0)                     # over budget: nothing
    assert gadget_exec._budget("ABC", 500, 100, {})[0] == 0.0
    monkeypatch.setattr(gadget_exec, "_council", lambda cache: {"error": "no market snapshot"})
    assert gadget_exec._budget("ABC", 500, 100, {}) == (0.0, "the War Council can't be read (no market snapshot)")


def _watch(sandbox_, tmp_path, monkeypatch, symbols, room, cap_room, hp=10000):
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    _council(monkeypatch, room, cap_room)
    monkeypatch.setattr(gadget_exec, "_budget", REAL_BUDGET)
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
                            "exit": {"target_pct": 50}})
    d = gadgets.load()
    for s in symbols:
        d["assign"][gadgets.key(g, s)] = {"gid": g, "symbol": s, "stage": "deployed"}
    gadgets.save(d)
    days = bars_from([100.0] * 100, start="2024-01-01")
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": days})
    monkeypatch.setattr(gadget_exec.game, "sync", lambda: {"sheet": {"hp": hp}})
    import dreadfox.raid as raid
    ids = iter(f"R-{k}" for k in range(10))
    monkeypatch.setattr(raid, "record_open", lambda *a, **k: next(ids))
    import dreadfox.wards as wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    b, logs = FakeBroker(), []
    now = datetime(2024, 6, 3, 14, 35, tzinfo=timezone.utc)
    gadget_exec.tick(b, {}, {s: {"price": 100.0} for s in symbols}, log=logs.append, now=now)
    return b, logs


def test_an_item_buys_only_whole_shares_that_fit_the_sector_room(sandbox, tmp_path, monkeypatch):  # noqa: F811
    # 5% of 10,000 HP = $500 = 5 shares at $100; Tech has $250 left: 2 whole shares ($200), never 2.5
    b, logs = _watch(sandbox, tmp_path, monkeypatch, ["ABC"], {"Tech": 250.0}, 10_000.0)
    assert b.orders == [("buy", "ABC", 2)]
    assert any("cut to 2 share(s)" in m and "Tech budget" in m for m in logs)


def test_items_in_one_sector_share_its_room_within_a_pass(sandbox, tmp_path, monkeypatch):  # noqa: F811
    # $350 left in Tech: the first item takes 3 shares ($300), the second finds $50: not one whole share
    b, logs = _watch(sandbox, tmp_path, monkeypatch, ["ABC", "XYZ"], {"Tech": 350.0}, 10_000.0)
    assert len(b.orders) == 1 and b.orders[0][2] == 3
    other = ({"ABC", "XYZ"} - {b.orders[0][1]}).pop()
    assert any(other in m and "no whole share fits" in m for m in logs)


def test_an_over_budget_sector_or_a_full_ceiling_buys_nothing(sandbox, tmp_path, monkeypatch):  # noqa: F811
    b, logs = _watch(sandbox, tmp_path, monkeypatch, ["ABC"], {"Tech": -5092.0}, 10_000.0)
    assert b.orders == [] and any("Tech budget has $0 left" in m for m in logs)
    b, logs = _watch(sandbox, tmp_path, monkeypatch, ["OIL"], {"Oil": 1000.0}, 40.0)
    assert b.orders == [] and any("exposure ceiling" in m for m in logs)


def test_the_buy_grows_with_the_sectors_weight_within_its_bounds(monkeypatch):
    monkeypatch.setattr(game, "asset_info", lambda sym, c=None: {"sector": {"KO": "Consumer", "XOM": "Oil",
                                                                             "NVDA": "Tech"}[sym]})
    cache = {"council": {"room": {}, "cap_room": 1e9, "weight": {"Consumer": 0.31, "Oil": 0.01, "Tech": 0.125},
                         "equal": 0.125}}
    cfg = {"weight_scaling": True, "weight_mult_min": 0.25, "weight_mult_max": 3.0}
    assert gadget_exec._weight_mult("KO", cache, cfg)[0] == pytest.approx(2.48)
    assert gadget_exec._weight_mult("NVDA", cache, cfg)[0] == pytest.approx(1.0)
    assert gadget_exec._weight_mult("XOM", cache, cfg)[0] == 0.25                    # never below the floor
    cache["council"]["weight"]["Consumer"] = 0.9
    assert gadget_exec._weight_mult("KO", cache, cfg)[0] == 3.0                      # nor above the top
    assert gadget_exec._weight_mult("KO", cache, {**cfg, "weight_scaling": False})[0] == 1.0
    assert gadget_exec._weight_mult("KO", {"council": {"error": "x"}}, cfg)[0] == 1.0
    assert gadget_exec._weight_mult("KO", {"council": {"room": {}, "cap_room": 1, "weight": {}, "equal": None}},
                                    cfg)[0] == 1.0                                    # the War Council is off


def test_a_bigger_buy_is_cut_to_the_per_order_cap(monkeypatch):
    _council(monkeypatch, {"Tech": 5000.0}, 5000.0)
    cache = {}
    gadget_exec._council(cache)["order_cap"] = 259.0
    assert gadget_exec._budget("ABC", 316, 70, cache) == (259.0, "the per-order cap is $259")


def test_a_heavily_funded_sector_buys_more_shares(sandbox, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gadget_exec, "_weight_mult", lambda sym, cache, cfg: (2.0, "x2.00 for Tech"))
    b, logs = _watch(sandbox, tmp_path, monkeypatch, ["ABC"], {"Tech": 10_000.0}, 10_000.0)
    assert b.orders == [("buy", "ABC", 10)]                    # 5% of 10,000 = $500, x2 = $1,000 = 10 at $100
