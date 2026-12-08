"""First start on a new computer: the checklist, and what a Robinhood login fills in by itself."""
import json

import pytest

from dreadfox import first_setup, rh_link


@pytest.fixture
def box(tmp_path, monkeypatch):
    ex = tmp_path / "local.example.json"
    ex.write_text(json.dumps({"trading_account": "YOUR_ROBINHOOD_ACCOUNT_NUMBER", "mcp_account": "YOUR_MCP_ACCOUNT_NUMBER",
                              "ntfy_topic": "dreadfox-<random>", "ntfy_reply_topic": "dreadfox-<random>-reply"}))
    monkeypatch.setattr(first_setup, "EXAMPLE", ex)
    monkeypatch.setattr(first_setup, "LOCAL", tmp_path / "local.json")
    monkeypatch.setattr(first_setup, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(first_setup, "claude_ok", lambda: False)
    monkeypatch.setattr(rh_link, "SESSION", tmp_path / "session.pickle")
    monkeypatch.setattr(rh_link, "_status_file", lambda: {})
    return tmp_path


def test_a_new_computer_gets_its_own_alert_topic_and_a_checklist(box):
    st = first_setup.status()
    cfg = json.loads((box / "local.json").read_text())
    assert cfg["ntfy_topic"].startswith("dreadfox-") and "<random>" not in cfg["ntfy_topic"]
    assert cfg["ntfy_reply_topic"] == cfg["ntfy_topic"] + "-reply"
    assert st == {"robinhood": False, "account": False, "account_hint": "", "claude": False,
                  "alerts_topic": cfg["ntfy_topic"], "paused": False, "done": False}
    assert first_setup.ensure_local()["ntfy_topic"] == cfg["ntfy_topic"]           # made once, then kept


def test_robinhood_login_fills_in_the_individual_account_and_starts_services(box, monkeypatch):
    first_setup.ensure_local()
    monkeypatch.setattr(first_setup, "_accounts", lambda: [
        {"account_number": "5RA11111", "type": "cash", "brokerage_account_type": "ira_roth"},
        {"account_number": "5QW22222", "type": "margin", "brokerage_account_type": "individual"}])
    monkeypatch.setattr(first_setup, "start_services", lambda: True)
    note = first_setup.after_robinhood_login()
    cfg = json.loads((box / "local.json").read_text())
    assert cfg["trading_account"] == cfg["mcp_account"] == "5QW22222"
    assert "••2222" in note and "services started" in note
    monkeypatch.setattr(first_setup, "_accounts", lambda: pytest.fail("account already set"))
    monkeypatch.setattr(first_setup, "start_services", lambda: False)
    assert first_setup.after_robinhood_login() == ""                                # an existing setup is left alone


def test_done_when_robinhood_account_and_claude_are_connected(box, monkeypatch):
    (box / "local.json").write_text(json.dumps({"trading_account": "5QW22222", "ntfy_topic": "dreadfox-abc"}))
    (box / "session.pickle").write_bytes(b"x")
    monkeypatch.setattr(rh_link, "_status_file", lambda: {"status": "connected"})
    monkeypatch.setattr(first_setup, "claude_ok", lambda: True)
    st = first_setup.status()
    assert st["done"] and st["account_hint"] == "••2222"
