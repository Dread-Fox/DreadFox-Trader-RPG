"""Control -> Sessions: validating the page and planning a day (pure; nothing is booked)."""
from datetime import date, datetime, timedelta

import pytest

from dreadfox import sessions as S

OPEN = {"is_open": True, "opens_at": "2026-12-02T14:30:00Z", "closes_at": "2026-12-02T21:00:00Z"}
HALF = {"is_open": True, "opens_at": "2026-11-27T14:30:00Z", "closes_at": "2026-11-27T18:00:00Z"}
CLOSED = {"is_open": False}


def base():
    return S.normalize({"premarket": {"time_mt": "06:45", "entries": False, "focus": "plan"}, "open": {},
                        "preclose": {"entries": True}, "close": {}, "event": {}, "forge": {}, "manual": {},
                        "overnight": {"time_mt": "Sun 18:15"}})


def test_old_config_converts_to_the_calendar_times():
    s = base()
    assert s["premarket"]["at"] == "open-45" and "time_mt" not in s["premarket"]
    assert s["overnight"] == {**s["overnight"], "at": "18:15", "days": ["Sun"], "when": "market open tomorrow"}
    assert "at" not in s["event"]
    assert s["preclose"]["entries"] and not s["premarket"]["entries"]


def test_a_market_day_books_the_four_day_sessions_from_the_calendar():
    p = S.plan_day(base(), date(2026, 12, 2), OPEN, OPEN)
    assert list(p) == ["premarket", "open", "preclose", "close"]
    assert [f"{t.astimezone(S.MT):%H:%M}" for t in p.values()] == ["06:45", "07:40", "13:30", "14:10"]


def test_a_half_day_shifts_the_close_sessions():
    p = S.plan_day(base(), date(2026, 11, 27), HALF, CLOSED)
    assert f"{p['preclose'].astimezone(S.MT):%H:%M}" == "10:30" and f"{p['close'].astimezone(S.MT):%H:%M}" == "11:10"


def test_closed_day_books_nothing_but_sunday_overnight_runs_before_a_market_monday():
    assert S.plan_day(base(), date(2026, 12, 5), CLOSED, CLOSED) == {}          # Saturday
    p = S.plan_day(base(), date(2026, 12, 6), CLOSED, OPEN)                     # Sunday, Monday trades
    assert list(p) == ["overnight"] and f"{p['overnight'].astimezone(S.MT):%H:%M}" == "18:15"
    assert S.plan_day(base(), date(2026, 12, 6), CLOSED, CLOSED) == {}          # Monday is a holiday


def test_user_sessions_and_off_switch():
    s = base()
    s["lunch"] = {"at": "11:15", "entries": True, "focus": "midday check"}
    s["weekend"] = {"at": "10:00", "days": ["Sat"], "when": "any day"}
    s["open"]["enabled"] = False
    s = S.validate(s)
    p = S.plan_day(s, date(2026, 12, 2), OPEN, OPEN)
    assert "open" not in p and f"{p['lunch'].astimezone(S.MT):%H:%M}" == "11:15"
    assert list(p).index("lunch") == 1                                           # sorted by time
    assert list(S.plan_day(s, date(2026, 12, 5), CLOSED, CLOSED)) == ["weekend"]
    assert S.describe(s["lunch"]) == "11:15 MT, Mon-Fri, market days only"
    assert S.describe(s["premarket"]) == "45 min before the open, Mon-Fri, market days only"


@pytest.mark.parametrize("change, msg", [
    (lambda s: s.pop("preclose"), "cannot be deleted"),
    (lambda s: s.update({"Lunch!": {"at": "11:00"}}), "session name"),
    (lambda s: s.update({"lunch": {"at": "25:00"}}), "not a clock time"),
    (lambda s: s.update({"lunch": {"at": "noon"}}), "use HH:MM"),
    (lambda s: s.update({"lunch": {"at": "open+30", "when": "any day"}}), "needs 'market open today'"),
    (lambda s: s.update({"lunch": {"at": "11:00", "days": []}}), "at least one day"),
    (lambda s: s.update({"lunch": {"at": "11:00", "when": "sometimes"}}), "runs on"),
])
def test_validation_refuses_bad_pages(change, msg):
    s = base()
    change(s)
    with pytest.raises(ValueError, match=msg):
        S.validate(s)


def test_save_rules_replace_the_sessions_and_keep_the_note():
    from dreadfox import control_panel as cp
    old = {"sessions": {"_note": "n", **base()}, "strategy": {"initial_stop_pct": 5},
           "exposure": {"max_total_invested_pct": 100}, "iron_purse": {"activate_pct": 3, "min_lock_pct": 1}}
    page = {k: v for k, v in base().items()}
    page["lunch"] = {"at": "11:15", "days": ["Mon"], "when": "market open today", "entries": False, "focus": "x",
                     "enabled": True}
    new = cp.apply_settings(old, {}, sessions=page)
    assert list(new["sessions"])[0] == "_note" and new["sessions"]["lunch"]["days"] == ["Mon"]
    assert "lunch" not in old["sessions"]
    assert S.runnable(new["sessions"])[-1] == "lunch" and "forge" not in S.runnable(new["sessions"])
    assert cp.covered_elsewhere("sessions.lunch.at")


def test_every_tickers_next_ex_dividend_date_from_the_cache(tmp_path, monkeypatch):
    import json
    from dreadfox import dividends as dv
    cal = tmp_path / "dividends.json"
    cal.write_text(json.dumps({"ts": "2026-12-02T10:00:00+00:00", "funds": {
        "LHX": {"ex_dividend_date": "2026-12-04", "dividend_per_share": "1.25", "distribution_frequency": "Quarterly"},
        "CF": {"ex_dividend_date": "2026-11-16", "dividend_per_share": "0.6", "distribution_frequency": "Quarterly"},
        "HL": {"ex_dividend_date": "2026-11-24", "dividend_per_share": "0.0042", "distribution_frequency": "Quarterly"},
        "PLTR": {"ex_dividend_date": None}}}))
    monkeypatch.setattr(dv, "CAL", cal)
    c = {"assets": {"LHX": {}, "CF": {}, "HL": {}, "PLTR": {}, "NEW": {}}}
    u = dv.upcoming(c, today=date(2026, 12, 2))
    assert set(u) == {"LHX", "CF", "HL"}                                         # no dividend, no row
    assert u["LHX"]["label"] == "ex-div Dec 4 · in 2 trading days · $1.25/sh"
    assert u["CF"]["estimated"] and u["CF"]["label"].startswith("ex-div Feb 15 (est., not declared)")   # 3rd Monday
    assert u["HL"]["label"].endswith("$0.0042/sh")
    assert dv.is_stale(c)                                                        # NEW was never fetched


def test_dividend_flag_follows_robinhoods_data(tmp_path, monkeypatch):
    import json
    from dreadfox import dividends as dv, game
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"assets": {"LHX": {"dividend": False}, "PLTR": {"dividend": True},
                                          "CF": {"dividend": True}, "NEW": {"dividend": True}}}))
    monkeypatch.setattr(game, "CONFIG", cfg)
    monkeypatch.setattr(game, "STATE", tmp_path)
    cal = {"funds": {"LHX": {"ex_dividend_date": (date.today() + timedelta(days=2)).isoformat(), "dividend_per_share": "1.25"},
                     "PLTR": {"ex_dividend_date": None, "dividend_per_share": None},
                     "CF": {"ex_dividend_date": (date.today() - timedelta(days=20)).isoformat(), "dividend_per_share": "0.6"},
                     "DNN": {"ex_dividend_date": "2012-07-02", "dividend_per_share": "0.2"}}}
    cfg.write_text(json.dumps({"assets": {**json.loads(cfg.read_text())["assets"], "DNN": {"dividend": True}}}))
    assert sorted(dv.sync_flags(cal)) == [("DNN", False), ("LHX", True), ("PLTR", False)]
    a = json.loads(cfg.read_text())["assets"]
    assert a["LHX"]["dividend"] and not a["PLTR"]["dividend"] and a["NEW"]["dividend"]   # no data: left alone
    assert dv.sync_flags(cal) == []                                                       # nothing left to fix
