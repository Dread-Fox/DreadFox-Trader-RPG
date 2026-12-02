"""Indicators on around-the-clock bars, trades only in regular hours (bars.py / backtest.py / ta.py)."""
from datetime import datetime, timedelta, timezone

from dreadfox import backtest, bars, recipes, ta


def _bars(days=4):
    """30-minute bars around the clock (Mon 2026-11-30 onward, UTC), price rising 0.1 per bar."""
    out, t, px = [], datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc), 100.0
    while t < datetime(2026, 11, 30, tzinfo=timezone.utc) + timedelta(days=days):
        ts = t.isoformat().replace("+00:00", "Z")
        out.append([ts, px, px + 0.2, px - 0.2, px + 0.1, 1000.0])
        t += timedelta(minutes=30)
        px += 0.1
    return bars.with_flags(out, "30m")


def test_flags_follow_the_regular_session_in_new_york():
    assert bars.flags("2026-12-01T14:30:00Z", "30m") == (True, True)       # 9:30-10:00 ET
    assert bars.flags("2026-12-01T14:00:00Z", "30m") == (False, True)      # 9:00-9:30: ends at the open, decide then
    assert bars.flags("2026-12-01T20:30:00Z", "30m") == (True, False)      # 15:30-16:00: fills, no decision after it
    assert bars.flags("2026-12-02T02:00:00Z", "30m") == (False, False)     # overnight
    assert bars.flags("2026-12-01T14:00:00Z", "1h") == (True, True)        # 9:00-10:00 overlaps the open
    assert bars.flags("2026-12-05T15:00:00Z", "30m") == (False, False)     # Saturday


def test_entries_and_exits_only_happen_in_regular_hours():
    b = _bars()
    r = recipes.validate({"tf": "30m", "entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
                          "exit": {"time_stop_bars": 2}})
    m = backtest.run(r, {"30m": b}, oath=False, keep_curve=False)
    assert m["trades"] > 3
    for t in m["trade_list"]:
        for when in (t["in"], t["out"]):
            assert bars.flags(when, "30m")[0], when                       # every fill on a regular-session bar


def test_vwap_resets_at_four_am_new_york_not_midnight_utc():
    assert ta._vwap_day("2026-12-02T01:00:00Z") == "2026-12-01"            # 20:00 ET belongs to Dec 1
    assert ta._vwap_day("2026-12-02T09:30:00Z") == "2026-12-02"            # 4:30 ET pre-market starts Dec 2
    assert ta._vwap_day("2026-12-01T14:30:00Z") == "2026-12-01"


def test_regular_session_bars_behave_as_before():
    rows = [[b["date"], b["open"], b["high"], b["low"], b["close"], b["volume"]] for b in _bars() if b["rth"]]
    plain = [{"date": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]} for r in rows]
    assert all(b.get("rth", True) and b.get("judge", True) for b in plain)
    assert bars.sessions(_bars()) == 4                                     # trading days, not calendar days


def test_the_session_is_part_of_a_strategy():
    base = {"tf": "30m", "entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
            "exit": {"time_stop_bars": 2}}
    reg, day = recipes.validate(base), recipes.validate({**base, "session": "24h"})
    assert "session" not in reg and day["session"] == "24h"            # regular = absent: old item ids unchanged
    assert recipes.gid(reg) != recipes.gid(day) and "24h indicators" in recipes.describe(day)
    daily = recipes.validate({**base, "tf": "1d", "session": "24h"})
    assert "session" not in daily                                      # daily bars have no extended hours
    data = {"30m": ["regular"], "24h:30m": ["around the clock"], "1d": ["days"]}
    assert backtest.view(data, reg) == {"30m": ["regular"], "1d": ["days"]}
    assert backtest.view(data, day) == {"30m": ["around the clock"], "1d": ["days"]}


def test_sell_rules_on_24h_indicators_also_watch_the_night_and_sell_at_the_open():
    b = _bars(days=5)
    k = next(j for j in range(90, len(b)) if not b[j]["rth"] and not b[j]["judge"])   # an overnight bar
    b[k]["volume"] = 1e6                                                           # the sell signal fires there only
    rule = {"tf": "30m", "entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
            "exit": {"exit_on": [{"block": "compare", "left": {"ind": "volume"}, "op": ">", "right": 1e5}]}}
    night = backtest.run(recipes.validate({**rule, "session": "24h"}), {"30m": b}, oath=False)
    t = night["trade_list"][0]
    assert t["why"] == "exit signal (outside regular hours)" and t["i_out"] > k and b[t["i_out"]]["rth"]
    assert all(not b[j]["rth"] for j in range(k, t["i_out"]))                      # at the first regular-hours bar
    day = backtest.run(recipes.validate(rule), {"30m": b}, oath=False)
    assert day["trades"] == 0                                                      # regular hours never saw it


def test_backtest_fills_in_the_items_trading_hours():
    b = _bars(days=5)
    reg = [x for x in b if x["rth"]]
    rule = recipes.validate({"tf": "30m", "entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
                             "exit": {"target_pct": 0.3}, "hours": "24h"})
    data = {"30m": reg, "24h:30m": b, "meta:all_day": False}
    phases = lambda m: {recipes.phase_of(t[w]) for t in m["trade_list"] for w in ("in", "out")}
    regular = backtest.run(rule, data, oath=False)
    assert phases(regular) == {"regular"}
    ext = backtest.run(rule, data, oath=False, hours="24h")          # no overnight market for this ticker
    assert "extended" in phases(ext) and "overnight" not in phases(ext) and ext["trades"] > regular["trades"]
    night_rule = recipes.validate({**rule, "session": "24h"})          # 24h indicators decide around the clock
    assert "overnight" not in phases(backtest.run(night_rule, data, oath=False, hours="24h"))
    allday = backtest.run(night_rule, {**data, "meta:all_day": True}, oath=False, hours="24h")
    assert "overnight" in phases(allday)
    dear = backtest.run(rule, data, oath=False, hours="24h", ext_cost_bps=50)
    assert dear["net_closed_pct"] < ext["net_closed_pct"]            # off-hours fills cost more


def test_trading_hours_are_part_of_a_strategy_and_both_are_tried():
    b = _bars(days=14)
    reg = [x for x in b if x["rth"]]
    data = {"30m": reg, "24h:30m": b, "meta:all_day": False}
    rule = recipes.validate({"tf": "30m", "entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
                             "exit": {"target_pct": 0.3}})
    assert "hours" not in rule and recipes.gid(rule) != recipes.gid({**rule, "hours": "24h"})
    st = {"oath": False, "min_lock_pct": 0.5, "cost_bps": 5, "trade_hours": "24h", "ext_cost_bps": 10}
    assert backtest.hours_of(rule, st) == "regular" and backtest.hours_of({**rule, "hours": "24h"}, st) == "24h"
    assert backtest.hours_of({**rule, "hours": "24h"}, {**st, "trade_hours": "regular"}) == "regular"
    best, res, info = backtest.try_hours(rule, data, st)
    assert set(info) == {"regular", "24h"} and res
    dominates = info["24h"]["score"] >= info["regular"]["score"] and info["24h"]["oos"] >= info["regular"]["oos"]
    assert best.get("hours", "regular") == ("24h" if dominates else "regular")
