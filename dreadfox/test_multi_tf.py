"""Multi-timeframe councils: 2-3 timeframes, each with its own rules, buying when they agree (evolve.py multi_tf)."""
import random

import pytest

from dreadfox import evolve, recipes


def _bars(n, tf, step, start=100.0, drift=0.1):
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
    out, p = [], start
    for k in range(n):
        p += drift * (1 if k % 3 else -2)
        d = (t0 + timedelta(minutes=step * k))
        out.append({"date": d.strftime("%Y-%m-%d") if tf == "1d" else d.isoformat(), "open": p, "high": p + 1,
                    "low": p - 1, "close": p + 0.2, "volume": 1000 + k})
    return out


def test_bred_councils_are_legal_and_use_every_kind_of_rule():
    seed = evolve.Seed(["rsi", "ma", "price_action", "macd"], "30m", ["1h", "1d"], "multi_tf")
    rnd = random.Random(7)
    pop = [seed.random(rnd) for _ in range(60)]
    for _ in range(400):
        a, b = rnd.sample(pop, 2)
        pop.append(evolve.mutate(evolve.crossover(a, b, rnd, seed), seed, rnd))
    for r in pop:
        v = recipes.validate(r)                                # always a legal recipe
        lg = recipes.legs(v)
        assert 2 <= len(lg) <= 3, recipes.describe(v)
        assert all(1 <= len(cs) <= 3 for cs in lg.values())
        assert v.get("agree") in (None, 2) and (not v.get("agree") or len(lg) == 3)
    # every timeframe gets used, some timeframe has several rules, named setups run on coarser bars, votes happen
    assert {t for r in pop for t in recipes.legs(r)} == {"30m", "1h", "1d"}
    assert any(len(cs) >= 2 for r in pop for cs in recipes.legs(r).values())
    assert any(c["block"] not in ("compare", "trend") and c.get("tf") for r in pop for c in r["entry"])
    assert any(r.get("agree") for r in pop)


def test_pinned_families_stay_on_their_timeframe():
    fams, tf, flt, plan = evolve.parse_plan(["ma@1d", "macd@1h", "rsi@30m"])
    assert tf == "30m" and flt == ["1h", "1d"] and ("ma", "1d") in plan
    seed = evolve.Seed(["ma@1d", "macd@1h", "rsi@30m"])
    assert seed.style == "multi_tf" and seed.tf == "30m"
    rnd = random.Random(3)
    for _ in range(80):
        r = seed.random(rnd)
        for c in r["entry"]:
            ind = (c.get("left") or c.get("ind") or {}).get("ind", "")
            t = c.get("tf") or "30m"
            if ind == "rsi":
                assert t == "30m"
            if ind.startswith("macd"):
                assert t == "1h"


def test_limits():
    with pytest.raises(ValueError):
        evolve.Seed(["rsi", "ma"], "1d", [], "multi_tf")           # needs two timeframes
    with pytest.raises(ValueError):
        evolve.parse_plan(["rsi@5m", "macd@30m", "ma@1h", "adx@1d"])   # at most three work together
    four = {"tf": "5m", "exit": {"target_pct": 1},
            "entry": [{"block": "rsi_below", "tf": t} for t in ("5m", "30m", "1h", "1d")]}
    with pytest.raises(ValueError):
        recipes.validate(four)


def test_the_vote():
    data = {"30m": _bars(400, "30m", 30), "1h": _bars(200, "1h", 60), "1d": _bars(30, "1d", 1440)}
    ms = recipes.Multi(data, "30m")
    yes = {"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}
    no = {"block": "compare", "left": {"ind": "close"}, "op": "<", "right": 0}
    r = recipes.validate({"tf": "30m", "exit": {"target_pct": 1}, "agree": 2,
                          "entry": [yes, {**yes, "tf": "1h"}, {**no, "tf": "1d"}]})
    assert r["agree"] == 2 and "any 2 of 3 timeframes agree" in recipes.describe(r)
    i = 300
    assert ms.entry(r, i)                                           # 2 of 3 agree
    assert not ms.entry({**r, "agree": None}, i)                    # all must agree: the daily says no
    r1 = recipes.validate({**r, "entry": [yes, {**no, "tf": "1h"}, {**no, "tf": "1d"}]})
    assert not ms.entry(r1, i)                                      # only 1 of 3


def test_named_setup_on_coarser_bars_sees_only_closed_bars():
    data = {"30m": _bars(400, "30m", 30), "1h": _bars(200, "1h", 60)}
    ms = recipes.Multi(data, "30m")
    c = recipes.validate({"tf": "30m", "exit": {"target_pct": 1},
                          "entry": [{"block": "up_days", "days": 2, "tf": "1h"}]})["entry"][0]
    assert c["tf"] == "1h"
    for i in range(5, 300):
        j = ms.idx("1h", i)
        assert ms.check(c, i) == (j is not None and j >= 1 and ms.S["1h"].check(c, j))
        assert ms.S["1h"].ends()[j] <= ms.b.ends()[i]


def test_pinned_timeframes_all_stay():
    seed = evolve.Seed(["ma@1d", "supertrend@1h", "rsi@30m"])
    rnd = random.Random(5)
    pop = [seed.random(rnd) for _ in range(30)]
    for _ in range(300):
        a, b = rnd.sample(pop, 2)
        pop.append(evolve.mutate(evolve.crossover(a, b, rnd, seed), seed, rnd))
    assert all(set(recipes.legs(r)) == {"30m", "1h", "1d"} for r in pop)
