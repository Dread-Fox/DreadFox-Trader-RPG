"""The tool catalog stays complete and honest: it matches the code and every job's allowlist."""
import re

from dreadfox import toolbox
import rh_individual.broker as b


def test_the_catalog_matches_the_code_and_every_allowlist():
    # fails when a command is added to a CLI or an allowlist without a catalog entry (or the reverse)
    assert toolbox.problems() == []


def test_each_job_sees_only_what_it_may_run():
    for job in toolbox.JOBS:
        text = toolbox.md(job)
        shown = re.findall(r"^- `([a-z_.]+ [a-z-]+|[a-z_.]+)[ `]", text, re.M)
        assert shown, job
        allow = toolbox.allowed(job)
        for cmd in shown:
            if cmd.startswith("get_"):
                continue
            assert toolbox.permitted(cmd, job, allow), (job, cmd)
    assert "rh_individual.broker" not in toolbox.md("forge")          # the forge places no orders
    assert "workshop submit" in toolbox.md("owl") and "broker" not in toolbox.md("owl")
    assert "workshop submit" not in toolbox.md("forge")               # naming tonight's best try is the owl's


def test_user_only_commands_are_never_shown():
    for job in toolbox.JOBS:
        t = toolbox.md(job)
        for cmd in ("settings apply", "settings reject", "memory set-doctrine", "game approve-level"):
            assert cmd not in t, (job, cmd)


def test_a_local_model_gets_a_broker_command_for_every_connector_tool():
    local, claude = toolbox.md("run", local=True), toolbox.md("run")
    assert "NOT available to you" in local and "NOT available" not in claude
    for tool in toolbox.allowed("run")["connector"]:
        if tool.startswith("get_"):
            assert tool in local, tool
    assert "`rh_individual.broker historicals SYM [INTERVAL] [SPAN]`" in local


def test_settings_map_splits_locked_from_unlocked():
    s = toolbox.settings_map()
    yours, locked = s.split("LOCKED")
    assert "iron_purse" in locked and "brain" in locked and "iron_purse" not in yours and "scanner" in yours


def test_historicals_reads_bars_like_the_connector(monkeypatch):
    monkeypatch.setattr(b, "login", lambda: None)
    seen = {}

    def hist(sym, interval, span, bounds):
        seen.update(interval=interval, span=span, bounds=bounds)
        return [{"begins_at": "2026-12-01T14:30:00Z", "open_price": "1", "high_price": "2", "low_price": "0.5",
                 "close_price": "1.5", "volume": 100}]
    monkeypatch.setattr(b.rh, "get_stock_historicals", hist)
    assert b.historicals("abc") == [{"date": "2026-12-01", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5,
                                     "volume": 100}]
    assert seen["bounds"] == "regular"
    b.historicals("abc", "5minute", "day")
    assert seen["bounds"] == "extended"                                # Robinhood allows it only for span=day
