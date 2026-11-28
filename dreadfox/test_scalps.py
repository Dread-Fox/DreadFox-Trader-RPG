"""Quick Strikes: VWAP-pullback replay and readiness."""
from dreadfox import scalps


def bar(c, h=None, l=None, v=1000):
    return {"high": h if h is not None else c + 0.05, "low": l if l is not None else c - 0.05, "close": c, "volume": v}


def test_vwap_is_volume_weighted():
    vw = scalps.vwap_series([bar(10, 10, 10, 100), bar(20, 20, 20, 300)])
    assert vw[0] == 10 and abs(vw[1] - 17.5) < 1e-9


def test_replay_counts_pullback_that_reaches_target():
    day = [bar(100)] * 6 + [bar(101), bar(101.2)]             # above VWAP
    day += [bar(100.6, l=100.3)]                               # pulls back to VWAP
    day += [bar(100.9), bar(101.4, h=101.5)]                   # +0.5% from VWAP reached
    r = scalps.replay_day(day, 0.5, 0.15)
    assert r["touches"] == 1 and r["wins"] == 1


def test_replay_counts_failed_pullback():
    day = [bar(100)] * 6 + [bar(101), bar(101.2), bar(100.5, l=100.3), bar(100.2), bar(99.8)]
    r = scalps.replay_day(day, 0.5, 0.15)
    assert r["touches"] == 1 and r["wins"] == 0


def test_evaluate_hit_rate_from_past_days_only():
    good = [bar(100)] * 6 + [bar(101), bar(101.2), bar(100.6, l=100.3), bar(101.4, h=101.5)]
    days = {"2026-11-20": good, "2026-11-23": good, "2026-11-24": good, "2026-11-25": good}
    ev = scalps.evaluate(days, "2026-11-25", None, {"take_profit_pct": 0.5, "vwap_touch_pct": 0.15, "lookback_days": 5})
    assert ev["touches"] == 3 and ev["hit_rate"] == 1.0 and ev["ready"] is False
