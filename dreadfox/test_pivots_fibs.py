"""Pivot points and Fibonacci retracements: the levels match the standard formulas (and Webull's chart), never read
the bar they decide on, and the blocks and the breeder's families use them."""
import random

import pytest

from dreadfox import bars as archive
from dreadfox import evolve, recipes, ta


def _bar(ts, o, h, l, c, tf="1h"):
    b = {"date": ts, "open": o, "high": h, "low": l, "close": c, "volume": 1000}
    b["rth"], b["judge"] = archive.flags(ts, tf)
    return b


def _nvda_week():
    """Around-the-clock 1h bars shaped like NVDA's week of Nov 30 - Dec 4 2026 (Robinhood): extended-hours high
    160.72 (Dec 1 pre-market), regular high 159.98, regular low 136.51, after-hours low 133.28, regular close 138.81,
    last after-hours print 133.63; then Monday Dec 7."""
    return [
        _bar("2026-11-27T15:00:00Z", 146, 148, 145, 147),            # the week before (partial: never counts)
        _bar("2026-11-30T15:00:00Z", 148.8, 150, 147.7, 149.4),
        _bar("2026-12-01T11:00:00Z", 157.4, 160.72, 157.2, 158.7),   # pre-market: the week's extended high
        _bar("2026-12-01T15:00:00Z", 159.8, 159.98, 156.4, 158.8),   # the regular high
        _bar("2026-12-04T15:00:00Z", 139.5, 139.6, 136.51, 137.3),   # the regular low
        _bar("2026-12-04T20:00:00Z", 138.4, 139.5, 137.2, 138.81),   # the regular close
        _bar("2026-12-04T23:00:00Z", 134.7, 134.7, 133.28, 133.9),   # after hours: the extended low
        _bar("2026-12-05T00:00:00Z", 134.0, 134.2, 133.5, 133.63),   # the week's last print
        _bar("2026-12-07T01:00:00Z", 134.0, 134.5, 133.8, 134.2),    # Sunday-night overnight: Monday's week
        _bar("2026-12-07T15:00:00Z", 129.2, 132.5, 128.9, 132.2),
    ]


def _ind(S, name, **p):
    return S.ind({"ind": name, **p})


def test_weekly_classic_pivots_match_webull_with_extended_hours():
    S = recipes.Series(_nvda_week(), "1h")
    got = {lv: _ind(S, f"pivot_{lv}", period=1, style=0, session=1)[-1] for lv in ta.PIVOT_LEVELS}
    want = {"p": 142.543, "r1": 151.807, "r2": 169.983, "r3": 179.247, "s1": 124.367, "s2": 115.103, "s3": 96.927}
    for lv, v in want.items():
        assert got[lv] == pytest.approx(v, abs=0.01), lv
    # the Sunday-night overnight bar already reads last week's lines (it trades into Monday)
    assert _ind(S, "pivot_r2", period=1, style=0, session=1)[-2] == pytest.approx(169.983, abs=0.01)
    # regular-hours bars only: H 159.98, L 136.51, C 138.81
    reg = {lv: _ind(S, f"pivot_{lv}", period=1, style=0, session=0)[-1] for lv in ("p", "r2", "s1")}
    assert reg == pytest.approx({"p": 145.1, "r2": 168.57, "s1": 130.22}, abs=0.01)


def test_pivots_wait_for_a_finished_period_and_never_read_the_current_one():
    S = recipes.Series(_nvda_week(), "1h")
    p = _ind(S, "pivot_p", period=1, session=1)
    assert p[:8] == [None] * 8                         # the first (partial) week never counts; this week isn't done
    bars = _nvda_week()
    bars[-1] = {**bars[-1], "high": 500.0, "low": 1.0, "close": 300.0}    # a wild current bar changes nothing
    assert _ind(recipes.Series(bars, "1h"), "pivot_p", period=1, session=1)[-1] == pytest.approx(p[-1])


def test_daily_pivots_styles_and_position():
    days = [{"date": f"2026-03-{d:02d}", "open": 100, "high": 110, "low": 90, "close": 105, "volume": 1}
            for d in (2, 3, 4)]
    S = recipes.Series(days, "1d")
    assert _ind(S, "pivot_p", period=0)[:2] == [None, None]            # day 1 is the "partial" first period
    assert _ind(S, "pivot_p", period=0)[2] == pytest.approx(305 / 3)
    assert _ind(S, "pivot_r1", period=0, style=1)[2] == pytest.approx(305 / 3 + 0.382 * 20)    # Fibonacci pivots
    assert _ind(S, "pivot_s3", period=0, style=2)[2] == pytest.approx(105 - 20 * 1.1 / 4)      # Camarilla
    pos = _ind(S, "pivot_pos", period=0)[2]                            # close 105, P 101.67, R1 113.33
    assert pos == pytest.approx((105 - 305 / 3) / (2 * 305 / 3 - 90 - 305 / 3))


def _swing_bars():
    """Daily bars: a low of 124 on day 3, a high of 170 on day 6, then drifting down."""
    lows = [130, 128, 124, 135, 150, 165, 160, 155, 150, 148]
    out = []
    for k, lo in enumerate(lows):
        hi = 170 if k == 5 else lo + 3
        out.append({"date": f"2026-04-{k + 1:02d}", "open": lo + 1, "high": hi, "low": lo, "close": lo + 2,
                    "volume": 1})
    return out


def test_fib_levels_both_directions_and_no_peeking():
    S = recipes.Series(_swing_bars(), "1d")
    i = 9                                              # previous 8 bars: low 124 (bar 2), high 170 (bar 5)
    rng = 170 - 124
    assert _ind(S, "fib_level", lookback=8, level=4, direction=0)[i] == pytest.approx(124 + 0.618 * rng)
    assert _ind(S, "fib_level", lookback=8, level=4, direction=1)[i] == pytest.approx(170 - 0.618 * rng)
    assert _ind(S, "fib_level", lookback=8, level=0)[i] == pytest.approx(124)
    assert _ind(S, "fib_level", lookback=8, level=6)[i] == pytest.approx(170)
    assert _ind(S, "fib_move", lookback=8)[i] == 1
    assert _ind(S, "fib_pos", lookback=8, direction=1)[i] == pytest.approx((170 - 150) / rng)
    assert _ind(S, "fib_level", lookback=8)[7] is None                 # not enough bars yet
    bars = _swing_bars()
    bars[9] = {**bars[9], "high": 999.0, "low": 1.0}                   # the decision bar's own extremes don't count
    assert _ind(recipes.Series(bars, "1d"), "fib_level", lookback=8)[9] == pytest.approx(124 + 0.618 * rng)


def test_fib_swing_ignores_after_hours_spikes_unless_asked():
    bars = [_bar(f"2026-12-0{d}T{h}:00:00Z", 130, 131, 129, 130) for d in (7, 8) for h in (15, 16, 17, 18)]
    bars.insert(4, _bar("2026-12-07T21:00:00Z", 130, 137, 123, 130))  # Dec 9-style bad print after hours
    bars.append(_bar("2026-12-09T15:00:00Z", 130, 131, 129, 130))
    S = recipes.Series(bars, "1h")
    assert _ind(S, "fib_level", lookback=8, level=0, session=0)[-1] == 129
    assert _ind(S, "fib_level", lookback=8, level=0, session=1)[-1] == 123


def test_pivot_and_fib_blocks_fire():
    days = [{"date": f"2026-03-{d:02d}", "open": 100, "high": 110, "low": 90, "close": 105, "volume": 1}
            for d in (2, 3)]                                           # P 101.67, S1 93.33, R1 113.33
    days.append({"date": "2026-03-04", "open": 96, "high": 99, "low": 93.4, "close": 97, "volume": 1})
    days.append({"date": "2026-03-05", "open": 110, "high": 116, "low": 109, "close": 115, "volume": 1})
    ms = recipes.Multi({"1d": days}, "1d")
    bounce = recipes._cond({"block": "pivot_bounce", "period": 0, "level": 1, "touch_pct": 0.2})
    brk = recipes._cond({"block": "pivot_breakout", "period": 0, "level": 1})
    assert ms.check(bounce, 2) and not ms.check(bounce, 3)
    assert not ms.check(brk, 2) and ms.check(brk, 3)  # 97 was under R1 113.33; 115 is over the new R1 99.53

    sw = _swing_bars()                                 # after the 124 -> 170 rise, pull back to the 38.2% line
    x = 170 - 0.382 * 46
    sw.append({"date": "2026-04-11", "open": 155, "high": 156, "low": x - 0.1, "close": x + 1, "volume": 1})
    ms = recipes.Multi({"1d": sw}, "1d")
    pull = recipes._cond({"block": "fib_pullback", "lookback": 9, "level": 2, "touch_pct": 0.3, "min_move_pct": 5})
    assert ms.check(pull, 10)
    assert not ms.check({**pull, "min_move_pct": 50}, 10)                  # the swing must be big enough
    assert not ms.check(recipes._cond({**pull, "block": "fib_rejection"}), 10)   # that one needs a fall


def test_breeder_families_make_valid_recipes():
    assert {"pivots", "fibonacci"} <= set(evolve.FAMILIES)
    rnd = random.Random(7)
    for tf in ("1d", "1h"):
        s = evolve.Seed(["pivots", "fibonacci"], tf, [], "free")
        for _ in range(80):
            c = s.cond(rnd)
            recipes.validate({"tf": tf, "entry": [c], "exit": {"trail_pct": 5}})
    cat = recipes.catalog()
    assert "pivot_r1" in cat and "fib_pullback" in cat and "Pivot settings" in cat
