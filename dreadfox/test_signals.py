from dreadfox.signals import entry_signal, manage, size, r_multiple

S = {"dip_pct_below_20d_high": 5.0, "require_close_above_prior_high": True, "initial_stop_pct": 3.0,
     "trail_trigger_pct": 6.0, "trail_pct": 3.0, "time_stop_days": 10}


def bars(highs):
    return [{"date": f"d{i}", "open": h - 1, "high": h, "low": h - 2, "close": h - 0.5}
            for i, h in enumerate(highs)]


def test_dip_and_bounce():
    b = bars([100] * 15 + [98, 96, 94, 93, 92, 91])        # 20d high 100, yesterday high 91
    sig = entry_signal(b, 92.5, S)                          # 7.5% below, above yesterday's high
    assert sig["signal"] and sig["stop"] == round(92.5 * 0.97, 2)


def test_dip_without_bounce_is_no_trade():
    b = bars([100] * 15 + [98, 96, 94, 93, 92, 91])
    assert not entry_signal(b, 90.0, S)["signal"]           # still falling


def test_no_dip():
    b = bars([100] * 21)
    sig = entry_signal(b, 101, S)
    assert not sig["signal"] and sig["reason"] == "no dip"


def test_needs_history():
    assert not entry_signal(bars([100] * 5), 90, S)["signal"]


def test_sizing():
    assert size(56.48, 656, 49.01)["qty"] == 0               # not enough mana
    assert size(56.48, 400, 5000)["qty"] == 7
    assert size(316.93, 656, 5000)["qty"] == 2


def test_manage_paths():
    t = {"entry": 100, "stop": 97, "trailing": False}
    assert manage(t, bars([102, 103]), 104, S)["action"] == "hold"
    assert manage(t, bars([102, 106.5]), 104, S)["action"] == "switch_to_trailing"   # intraday peak counts
    assert manage(t, bars([101] * 9), 101, S)["action"] == "exit_time_stop"           # 10th day
    assert manage({**t, "trailing": True}, bars([101] * 20), 101, S)["action"] == "hold"


def test_r():
    assert r_multiple(100, 97, 106) == 2.0 and r_multiple(100, 97, 97) == -1.0
