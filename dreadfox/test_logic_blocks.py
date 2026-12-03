"""Logic blocks (all / not / within / held_for), gated sells (armed), trend slope, min hold and cooldown."""
from datetime import date, timedelta

import pytest

from dreadfox import backtest, recipes

CL = {"ind": "close"}


def C(left, op, right):
    return {"block": "compare", "left": left, "op": op, "right": right}


def _daily(closes):
    d0 = date(2025, 1, 1)
    return [{"date": (d0 + timedelta(days=k)).isoformat(), "open": c, "high": c + 0.2, "low": c - 0.2, "close": c,
             "volume": 1000} for k, c in enumerate(closes)]


def _run(recipe, closes):
    r = recipes.validate(recipe)
    return backtest.run(r, {"1d": _daily(closes)}, oath=True, cost_bps=0)


# up to 120, then back down: "sell below 105, but only once it has been above 110" needs memory
PATH = [100.0] * 70 + [100 + 2 * k for k in range(1, 11)] + [120 - k for k in range(1, 30)]


def test_armed_sell_remembers_its_precondition():
    gate = {"block": "armed", "arm": [C(CL, ">", 110)], "then": [C(CL, "<", 105)]}
    m = _run({"tf": "1d", "entry": [C(CL, ">", 0)], "exit": {"exit_on": [gate]}}, PATH)
    first = m["trade_list"][0]
    assert first["why"] == "exit signal" and PATH[first["i_out"] - 1] < 105
    same_bar = {"block": "all", "of": [C(CL, ">", 110), C(CL, "<", 105)]}     # never both at once
    m2 = _run({"tf": "1d", "entry": [C(CL, ">", 0)], "exit": {"exit_on": [same_bar]}}, PATH)
    assert m2["trades"] == 0 and m2["open"]


def test_logic_blocks():
    ms = recipes.Multi({"1d": _daily(PATH)}, "1d")
    up = C(CL, ">", 110)
    i = 79                                                    # close 120, the top of the climb
    assert ms.check({"block": "not", "of": C(CL, "<", 110)}, i)
    assert ms.check({"block": "all", "of": [up, C(CL, "<", 121)]}, i)
    assert ms.check({"block": "held_for", "bars": 5, "of": up}, i)        # 112..120
    assert not ms.check({"block": "held_for", "bars": 8, "of": up}, i)
    assert ms.check({"block": "within", "bars": 3, "of": up}, 90)     # the last 3: 111, 110, 109
    assert not ms.check({"block": "within", "bars": 3, "of": up}, 95)
    rising = {"block": "trend", "ind": CL, "dir": "rising", "bars": 3}
    assert ms.check(rising, i) and ms.check({**rising, "min_slope": 1.5}, i)
    assert not ms.check({**rising, "min_slope": 2.5}, i)                 # +2 a bar


def test_validation_rules():
    ok = {"tf": "1d", "entry": [C(CL, ">", 0)], "exit": {"target_pct": 5}}
    with pytest.raises(ValueError):                                       # armed only as a sell rule
        recipes.validate({**ok, "entry": [{"block": "armed", "arm": [C(CL, ">", 1)], "then": [C(CL, "<", 1)]}]})
    deep = C(CL, ">", 0)
    for _ in range(5):
        deep = {"block": "not", "of": deep}
    with pytest.raises(ValueError):
        recipes.validate({**ok, "entry": [deep]})
    # behaviours are stored only when on: older recipes keep their ids
    assert recipes.gid(recipes.validate(ok)) == recipes.gid(recipes.validate(
        {**ok, "exit": {"target_pct": 5, "min_hold_bars": 0, "cooldown_bars": 0}}))
    r = recipes.validate({**ok, "exit": {"target_pct": 5, "cooldown_bars": 4, "min_hold_bars": 2}})
    assert "no new buy for 4 bars" in recipes.describe(r) and "wait 2 bars" in recipes.describe(r)


def test_min_hold_and_cooldown():
    climb = [100.0] * 61 + [100 * 1.02 ** k for k in range(1, 80)]
    base = {"tf": "1d", "entry": [C(CL, ">", 0)], "exit": {"exit_on": [C(CL, ">", 0)]}}
    quick = _run(base, climb)["trade_list"]
    assert min(t["bars"] for t in quick) <= 2
    held = _run({**base, "exit": {"exit_on": [C(CL, ">", 0)], "min_hold_bars": 5}}, climb)["trade_list"]
    assert held and min(t["bars"] for t in held) >= 5
    cool = _run({**base, "exit": {"exit_on": [C(CL, ">", 0)], "cooldown_bars": 6}}, climb)["trade_list"]
    assert len(cool) >= 2 and all(b["i_in"] - a["i_out"] >= 6 for a, b in zip(cool, cool[1:]))


def test_a_dip_buy_does_not_restart_the_trailing_stop():
    # buy at 113, ride to 133, fall back: a fresh signal at 113 buys the dip; the 17% trail still counts from the
    # 133.2 peak (sells near 110.6), where a restarted trail would ride on down to about 93
    path = [113.0] * 70 + [113 + 2 * k for k in range(1, 11)] + [133 - 2 * k for k in range(1, 11)] + \
        [113 - 0.5 * k for k in range(1, 20)]
    r = recipes.validate({"tf": "1d", "entry": [C(CL, "<", 115)],
                          "exit": {"stop_pct": 30, "trail_pct": 17, "max_layers": 2}})
    t = backtest.run(r, {"1d": _daily(path)}, oath=False, cost_bps=0)["trade_list"][0]
    assert t["layers"] == 2 and t["why"] == "stop"
    assert t["px_out"] == pytest.approx(133.2 * 0.83, abs=0.5)


def test_a_dip_buy_does_not_switch_on_a_trail_that_was_not_running():
    # buy at 100, peak 102 (the 2%-after-3% trail is not on), gap down to 90: the dip buy lowers the average to ~95,
    # but the trail still switches on from the first buy (103), so nothing is sold at 90
    path = [100.0] * 70 + [102.0] * 3 + [90.0] * 5 + [90 + 2 * k for k in range(1, 11)] + [110 - k for k in range(1, 8)]
    t = _run({"tf": "1d", "entry": [C(CL, "<", 101)], "exit": {"trail_pct": 2, "trail_after_pct": 3, "max_layers": 2}},
             path)["trade_list"][0]
    assert t["layers"] == 2 and t["px_out"] > 100


def test_compound_setups_are_tunable_rules():
    import random
    from dreadfox import evolve, recipes
    bars = []
    px = 100.0
    rnd = random.Random(2)
    for k in range(400):
        o = px
        px = max(5.0, px * (1 + rnd.gauss(0.0005, 0.02)))
        bars.append({"date": f"2024-{1 + k // 28 % 12:02d}-{1 + k % 28:02d}", "open": o, "high": max(o, px) * 1.01,
                     "low": min(o, px) * 0.99, "close": px, "volume": 1e6 * (1 + rnd.random())})
    ms = recipes.Multi({"1d": bars}, "1d")
    for b in recipes.COMPOUND:
        c = recipes._cond({"block": b})                       # every setting has a default and a range
        assert set(c) - {"block"} == set(recipes.BLOCKS[b][1])
        assert isinstance(sum(ms.check(c, i) for i in range(len(bars))), int)
    assert recipes._cond({"block": "trend_dip_atr", "atr_mult": 99})["atr_mult"] == 5     # clamped to its range
    c = evolve._templates("compound", random.Random(1))
    assert c["block"] in recipes.COMPOUND and recipes._cond(c)


def test_rsi_derivative_and_ichimoku_signals():
    import random
    from dreadfox import recipes, ta
    rnd, bars, px = random.Random(5), [], 100.0
    for k in range(300):
        o = px
        px = max(5.0, px * (1 + rnd.gauss(0.001, 0.02)))
        bars.append({"date": f"2024-{1 + k // 28 % 12:02d}-{1 + k % 28:02d}", "open": o, "high": max(o, px) * 1.01,
                     "low": min(o, px) * 0.99, "close": px, "volume": 1e6})
    ms = recipes.Multi({"1d": bars}, "1d")
    S = ms.b
    r, s = S.ind({"ind": "rsi", "period": 14}), S.ind({"ind": "rsi_slope", "period": 14, "lag": 3})
    assert s[100] == r[100] - r[97]
    a = S.ind({"ind": "rsi_accel", "period": 14, "lag": 3})
    assert a[100] == s[100] - s[97]
    n = len(bars)
    where = [sum(ms.check(recipes._cond({"block": b}), i) for b in ("ichimoku_above_cloud", "ichimoku_below_cloud",
                                                                    "ichimoku_in_cloud")) for i in range(n)]
    assert set(where[100:]) == {1}                      # every bar is exactly one of above / in / below the cloud
    for b in recipes.ICHIMOKU:                          # every length tunable
        assert {"tenkan", "kijun", "senkou"} <= set(recipes._cond({"block": b, "kijun": 30}))
    top = S.ind({"ind": "ichimoku_cloud_top", "tenkan": 9, "kijun": 26, "senkou": 52})
    sa, sb = S.ind({"ind": "ichimoku_span_a"}), S.ind({"ind": "ichimoku_span_b"})
    assert top[200] == max(sa[200], sb[200])


def _walk_bars(n=420, seed=9):
    import random
    rnd, bars, px = random.Random(seed), [], 100.0
    for k in range(n):
        o = px
        px = max(5.0, px * (1 + rnd.gauss(0.0008, 0.02)))
        bars.append({"date": f"2023-{1 + k // 28 % 12:02d}-{1 + k % 28:02d}", "open": o, "high": max(o, px) * 1.01,
                     "low": min(o, px) * 0.99, "close": px, "volume": 1e6 * (0.5 + rnd.random())})
    return bars


def test_the_old_forge_conditions_all_run_and_tune():
    from dreadfox import recipes
    ms = recipes.Multi({"1d": _walk_bars()}, "1d")
    assert len(recipes.FORGE) >= 50
    for b, (_, ps) in recipes.FORGE.items():
        c = recipes._cond({"block": b})
        assert set(c) - {"block"} == set(ps)
        fired = sum(ms.check(c, i) for i in range(len(ms.b.bars)))
        assert isinstance(fired, int)
    # displacement is its own Ichimoku setting; the default reads exactly the classic cloud
    S = ms.b
    assert S.ind({"ind": "ichimoku_span_a"}) == S.ind(recipes._ref({"ind": "ichimoku_span_a"}))
    assert S.ind({"ind": "ichimoku_span_a", "displacement": 30}) != S.ind({"ind": "ichimoku_span_a"})


def test_the_breeder_wraps_conditions_in_logic_and_nudges_nested_numbers():
    import random
    from dreadfox import evolve, recipes
    s = evolve.Seed(["ichimoku", "ttm", "heikin_ashi", "ribbon", "rel_volume"], "1d", [], "free")
    rnd = random.Random(1)
    kinds = {s.cond(rnd)["block"] for _ in range(300)}
    assert {"within", "held_for", "not", "any"} <= kinds
    c = {"block": "within", "bars": 5, "of": {"block": "compare", "left": {"ind": "ichimoku_future_span_a", "kijun": 26},
                                              "op": ">", "right": {"ind": "ichimoku_future_span_b", "kijun": 26}}}
    for _ in range(60):
        evolve._nudge(c, rnd)
        inner = c["of"]
        assert inner["left"].get("kijun") == inner["right"].get("kijun")    # shared settings move together
    recipes.validate({"tf": "1d", "entry": [c], "exit": {"trail_pct": 5}})
