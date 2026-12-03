"""Talking to the Warden: his chat log, his tools (lab only, no trading) and handing a lab run to the Fox."""
import json

import pytest

from dreadfox import gadgets, toolbox, warden_chat as wc, workshop


@pytest.fixture
def chat(tmp_path, monkeypatch):
    d = tmp_path / "chat"
    monkeypatch.setattr(wc, "CHAT", d)
    monkeypatch.setattr(wc, "HISTORY", d / "history.jsonl")
    monkeypatch.setattr(wc, "BUSY", d / "busy")
    monkeypatch.setattr(wc, "VIEW_FROM", d / "view_from.json")
    started = []
    monkeypatch.setattr(wc.subprocess, "Popen", lambda *a, **k: started.append(a) or type("P", (), {"pid": 999999999})())
    return started


def test_a_message_starts_one_warden_and_waits_for_his_reply(chat):
    wc.send("what would you try on MU?")
    assert len(chat) == 1 and wc.awaiting_reply()
    wc.append("warden", "Hourly trend surges, hoo.")
    assert not wc.awaiting_reply()
    assert [h["role"] for h in wc.visible()] == ["user", "warden"]
    with pytest.raises(ValueError):
        wc.send("   ")


def test_clear_hides_the_pane_but_he_remembers(chat):
    wc.append("user", "old idea")
    wc.clear_view()
    assert wc.visible() == [] and wc.hidden_count() == 1 and len(wc.history()) == 1
    wc.show_all()
    assert len(wc.visible()) == 1


def test_the_warden_can_breed_and_propose_but_never_trade_or_switch_items():
    t = toolbox.md("wardenchat")
    for cmd in ("workshop evolve", "workshop test", "workshop propose", "workshop chart", "items catalog"):
        assert cmd in t, cmd
    for cmd in ("broker", "items deploy", "items recall", "items crown", "workshop crown", "workshop submit",
                "settings set", "raid"):
        assert cmd not in t, cmd
    assert "workshop propose" not in toolbox.md("owl") and "workshop propose" not in toolbox.md("chat")


def test_a_proposal_becomes_a_blueprint_in_the_current_line_up(tmp_path, monkeypatch):
    monkeypatch.setattr(workshop, "LAB", tmp_path / "lab")
    monkeypatch.setattr(workshop, "BLUEPRINTS", tmp_path / "blueprints.json")
    monkeypatch.setattr(workshop, "EVENTS", tmp_path / "events.jsonl")
    monkeypatch.setattr(workshop, "CURRENT", tmp_path / "current.json")
    monkeypatch.setattr(workshop, "stats", lambda r, s, data=None: {})
    (tmp_path / "current.json").write_text(json.dumps({"day": "2026-12-02", "tickers": []}))
    (tmp_path / "lab").mkdir()
    rec = {"id": "L-1", "symbol": "MU", "recipe": {"tf": "1h"}, "tf": "1h", "score": 12.0, "oos": 2.0,
           "champion_score": 5.0, "beats": True, "rules": "x", "trades": 14, "oos_trades": 4}
    (tmp_path / "lab" / "L-1.json").write_text(json.dumps(rec))
    from dreadfox import brain, chat, warden_study as ws
    started = []
    monkeypatch.setattr(workshop, "DIR", tmp_path / "hunts")
    monkeypatch.setattr(ws, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(ws, "FORGE_STATUS", tmp_path / "forge_status.json")
    monkeypatch.setattr(ws, "launch_forge", lambda why, log=None: started.append(why) or True)
    monkeypatch.setattr(brain, "forge_waits_for_claude", lambda: False)
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    out = workshop.propose("L-1", "Siliconforged Test Blade", "from our talk")
    assert started and "Siliconforged Test Blade (MU)" in started[0] and "forge started on it now" in out
    assert not ws.forge_proposals()                     # already forged: no second forge for it
    bp = workshop.blueprints()[0]
    assert bp["id"] == "B-2026-12-02-MU-W1" and bp["status"] == "new" and bp["lab"] == "L-1" and "B-2026-12-02-MU-W1" in out
    assert "already" in workshop.propose("L-1", "Again", "")
    o = gadgets._origin({"blueprint": bp["id"], "forged_by": "fox"})
    assert o["symbol"] == "MU" and o["day"] == "2026-12-02" and "chat" in o["text"]
    assert gadgets._origin({"blueprint": "B-2026-11-30-NVDA"})["symbol"] == "NVDA"
