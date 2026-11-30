"""Chat settings proposals and standing orders (on a temp config/state, never the real ones)."""
import json

import pytest

from dreadfox import game, settings


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    cfg = json.loads(game.CONFIG.read_text())
    cfile = tmp_path / "config.json"
    cfile.write_text(json.dumps(cfg))
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setattr(game, "CONFIG", cfile)
    monkeypatch.setattr(game, "STATE", state)
    monkeypatch.setattr(game, "sync", lambda: None)
    monkeypatch.setattr(settings, "PENDING", state / "chat" / "pending.json")
    monkeypatch.setattr(settings, "STANDING", state / "standing_orders.json")
    monkeypatch.setattr(settings, "CHANGES", state / "config_changes.jsonl")
    return cfile


def test_propose_waits_for_apply(sandbox):
    before = json.loads(sandbox.read_text())["exposure"]["max_total_invested_pct"]       # the user's current value
    r = settings.propose("exposure.max_total_invested_pct", "200", "user asked")
    assert r["status"] == "pending_user_apply" and r["old"] == before and r["new"] == 200.0 and r["locked"]
    assert json.loads(sandbox.read_text())["exposure"]["max_total_invested_pct"] == before   # unchanged
    settings.apply(r["id"])
    assert json.loads(sandbox.read_text())["exposure"]["max_total_invested_pct"] == 200.0
    assert settings._read(settings.PENDING, []) == []


def test_reject_and_types(sandbox):
    r = settings.propose("iron_purse.enabled", "off", "test")
    assert r["new"] is False
    settings.reject(r["id"])
    assert json.loads(sandbox.read_text())["iron_purse"]["enabled"] is True
    with pytest.raises(ValueError):
        settings.propose("iron_purse.activate_pct", "lots", "bad type")
    with pytest.raises(KeyError):
        settings.propose("no.such.setting", "1", "missing")
    with pytest.raises(ValueError):
        settings.propose("iron_purse", "{}", "whole section")


def test_newest_proposal_per_path_wins(sandbox):
    settings.propose("atr.trail_mult", "3", "a")
    settings.propose("atr.trail_mult", "2.5", "b")
    pend = settings._read(settings.PENDING, [])
    assert len(pend) == 1 and pend[0]["new"] == 2.5


def test_standing_orders(sandbox):
    o = settings.standing_add("don't sell SPCX this week")
    assert [x["order"] for x in settings.standing()] == ["don't sell SPCX this week"]
    settings.standing_remove(o["id"])
    assert settings.standing() == []


def test_run_notes_dont_count_as_replies(tmp_path, monkeypatch):
    from dreadfox import chat
    monkeypatch.setattr(chat, "CHAT", tmp_path)
    monkeypatch.setattr(chat, "HISTORY", tmp_path / "history.jsonl")
    assert not chat.awaiting_reply()
    chat.append("user", "sell 5 MU?")
    assert chat.awaiting_reply()
    chat.append("fox", "premarket: MU gapped up 4%", note=True)      # a run's note in between
    chat.append("system", "something")
    assert chat.awaiting_reply()                                     # still owes the user an answer
    chat.append("fox", "Done: 5 MU on a 2.4% trailing stop.")
    assert not chat.awaiting_reply()


def test_clearing_the_view_keeps_the_foxs_context(tmp_path, monkeypatch):
    from dreadfox import chat
    monkeypatch.setattr(chat, "CHAT", tmp_path)
    monkeypatch.setattr(chat, "HISTORY", tmp_path / "history.jsonl")
    monkeypatch.setattr(chat, "VIEW_FROM", tmp_path / "view_from.json")
    chat.append("user", "first")
    chat.append("fox", "answer")
    import time
    time.sleep(1.1)
    chat.clear_view()
    time.sleep(1.1)
    chat.append("user", "after the clear")
    assert [h["text"] for h in chat.visible()] == ["after the clear"] and chat.hidden_count() == 2
    assert [h["text"] for h in chat.history()] == ["first", "answer", "after the clear"]   # the Fox's context
    chat.show_all()
    assert len(chat.visible()) == 3 and chat.hidden_count() == 0
