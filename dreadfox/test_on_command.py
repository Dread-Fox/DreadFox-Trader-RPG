"""The Fox changes skills and spells on the user's command (the user's rule, 2026-12-09): he creates, edits and
switches skills, switches and tunes spells and casts custom guard spells, at once, but only with words the user
really wrote in chat recently; custom guard spells are enforced by the broker's guard on every order."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from dreadfox import chat, command, game, skills, spells

NOW = datetime.now(timezone.utc)


@pytest.fixture
def box(tmp_path, monkeypatch):
    cfg = {"brink_ward": {"enabled": True, "block_pct": 10.0, "sell_pct": 3.0},
           "iron_purse": {"enabled": True, "min_lock_pct": 0.5},
           "daily_loss_limit": {"enabled": True}, "leveraged_exit": {"enabled": True},
           "patience": {"enabled": True}, "scalping": {"autopilot": False},
           "sector_weights": {"enabled": True},
           "assets": {"TQQQ": {"sectors": ["Technology"]}, "GDX": {"sectors": ["Gold & Silver Miners"]}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    monkeypatch.setattr(game, "CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(game, "STATE", tmp_path)
    monkeypatch.setattr(game, "append", lambda *a, **k: None)
    monkeypatch.setattr(game, "sync", lambda: {})
    monkeypatch.setattr(command, "tell", lambda t: None)
    monkeypatch.setattr(skills, "F", tmp_path / "skills.json")
    (tmp_path / "skills.json").write_text(json.dumps({"skills": [
        {"id": "SK-warcn", "name": "War Council", "rules": ["Buy only in funded sectors."], "directions": [],
         "augmentations": [], "scope": {"tickers": [], "sectors": [], "sessions": []}, "status": "active",
         "rank": 1, "builtin": True, "backed_by": "sector_weights.enabled"}]}))
    hist = [{"ts": (NOW - timedelta(hours=30)).isoformat(), "role": "user", "text": "turn off the oath forever"},
            {"ts": (NOW - timedelta(minutes=5)).isoformat(), "role": "user",
             "text": "Please make a skill that says never chase big gaps, switch off the War Council, set the "
                     "Brink Ward block to 8% and never let TQQQ go over $3,000"},
            {"ts": (NOW - timedelta(minutes=4)).isoformat(), "role": "fox", "text": "switch off the oath now"}]
    monkeypatch.setattr(chat, "history", lambda n=None: hist)
    return tmp_path


def test_the_users_words_must_be_recent_and_their_own(box):
    assert command.check("never chase big gaps")
    assert command.check("“Switch off the   War Council”")                # quotes and spacing don't matter
    for bad in ("switch off the oath now",          # the Fox wrote that, not the user
                "turn off the oath forever",        # more than a day old
                "make every trade huge",            # never said
                "gaps"):                            # too short to be a command
        with pytest.raises(ValueError):
            command.check(bad)


def test_the_fox_creates_edits_and_switches_skills_on_command(box):
    s = skills.create({"name": "Never chase gaps", "rules": ["Never buy a ticker up more than 4% at the open."]},
                      "never chase big gaps")
    assert s["status"] == "active" and s["on_command"] and "Never chase gaps" in skills.md(chat=True)
    e = skills.edit(s["id"], {"name": "Never chase gaps", "rules": ["Never buy a ticker up more than 3%."]},
                    "never chase big gaps")
    assert e["rank"] == s["rank"] and "3%" in skills.md(chat=True) and "4%" not in skills.md(chat=True)
    skills.fox_switch("SK-warcn", False, "switch off the War Council")
    assert game.cfg()["sector_weights"]["enabled"] is False                # the built-in's code follows
    with pytest.raises(ValueError):
        skills.create({"name": "Huge trades", "rules": ["Always buy 10x."]}, "make every trade huge")
    with pytest.raises(ValueError):
        skills.fox_switch("SK-warcn", True, "switch off the oath now")


def test_the_fox_switches_and_tunes_spells_on_command(box):
    spells.fox_set("brink_ward", "block_pct", "8", "set the Brink Ward block to 8%")
    assert game.cfg()["brink_ward"]["block_pct"] == 8.0
    spells.fox_switch("brink_ward", False, "set the Brink Ward block to 8%")
    assert not spells.is_on("brink_ward")
    with pytest.raises(ValueError):
        spells.fox_set("brink_ward", "enabled", "false", "set the Brink Ward block to 8%")   # that's `switch`
    with pytest.raises(ValueError):
        spells.fox_set("brink_ward", "nonsense", "1", "set the Brink Ward block to 8%")
    with pytest.raises(ValueError):
        spells.fox_switch("iron_purse", False, "turn off the oath forever")   # stale words
    assert spells.is_on("iron_purse")
    log = (box / "config_changes.jsonl").read_text()
    assert "on the user's command" in log and "block_pct" in log


def test_custom_guard_spells_are_cast_listed_and_enforced(box):
    cap = spells.fox_create({"name": "TQQQ Cap", "side": "buy", "tickers": ["tqqq"], "max_position_dollars": 3000,
                             "why": "keep leverage in check"}, "never let TQQQ go over $3,000")
    assert cap["id"].startswith("CS-")
    row = next(r for r in spells.listing() if r["id"] == cap["id"])
    assert row["kind"] == "custom" and row["on"] and row["path"] == f"custom_spells.{cap['id']}.enabled"
    b = spells.custom_block
    assert b("TQQQ", "buy", 10, 50.0, held_qty=lambda: 40) is None                  # $2,500: fine
    assert "over its cap" in b("TQQQ", "buy", 20, 50.0, held_qty=lambda: 50)        # $3,500
    assert b("TQQQ", "sell", 100, 50.0, held_qty=lambda: 100) is None               # caps limit buys only
    assert b("GDX", "buy", 1000, 50.0, held_qty=lambda: 0) is None                  # other tickers
    spells.fox_create({"name": "Late Buys", "side": "buy", "sectors": ["Gold & Silver Miners"], "refuse": True,
                       "window_et": {"from": "15:30", "to": "16:00"}}, "never let TQQQ go over $3,000")
    late = datetime(2026, 12, 9, 20, 45, tzinfo=timezone.utc)                      # 15:45 ET
    early = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)                      # 10:00 ET
    assert "Late Buys" in b("GDX", "buy", 1, 50.0, now=late) and b("GDX", "buy", 1, 50.0, now=early) is None
    spells.fox_switch(cap["id"], False, "never let TQQQ go over $3,000")
    assert b("TQQQ", "buy", 100, 50.0, held_qty=lambda: 0) is None                 # switched off
    pct = spells.fox_create({"name": "Pct Cap", "side": "buy", "tickers": ["TQQQ"], "max_position_pct": 50},
                            "never let TQQQ go over $3,000")
    assert "over its cap" in b("TQQQ", "buy", 10, 100.0, held_qty=lambda: 0, equity=lambda: 1500)
    spells.fox_create({"name": "Pct Cap", "side": "buy", "tickers": ["TQQQ"], "max_position_pct": 100},
                      "never let TQQQ go over $3,000", sid=pct["id"])                 # edited
    assert b("TQQQ", "buy", 10, 100.0, held_qty=lambda: 0, equity=lambda: 1500) is None
    for bad in ({"name": "No effect", "side": "buy"},
                {"name": "Two effects", "refuse": True, "max_position_dollars": 5},
                {"name": "Sell cap", "side": "sell", "max_position_dollars": 5},
                {"name": "Bad time", "refuse": True, "window_et": {"from": "25:00", "to": "26:00"}}):
        with pytest.raises(ValueError):
            spells.fox_create(bad, "never let TQQQ go over $3,000")
    with pytest.raises(ValueError):
        spells.fox_create({"name": "Sneaky", "refuse": True}, "make every trade huge")


def test_the_broker_guard_asks_the_custom_spells():
    import inspect
    from rh_individual import broker
    assert "spells.custom_block" in inspect.getsource(broker._guard)


@pytest.fixture
def cards(box, monkeypatch):
    from dreadfox import confirmations
    monkeypatch.setattr(confirmations, "F", box / "confirm.json")
    said = []
    monkeypatch.setattr(chat, "append", lambda role, text, note=False: said.append(text))
    return confirmations, said


def test_a_prepared_change_waits_for_the_users_yes(cards):
    cf, said = cards
    it = cf.prepare("spell_create", {"p": {"name": "TQQQ Cap", "side": "buy", "tickers": ["TQQQ"],
                                           "max_position_dollars": 3000}}, "never let TQQQ go over $3,000")
    assert "Cast a new guard spell" in it["title"] and "$3,000" in it["detail"]
    assert spells._custom() == {} and len(cf.pending()) == 1                       # nothing yet
    cf.answer(it["id"], True)
    assert [r["name"] for r in spells._custom().values()] == ["TQQQ Cap"] and cf.pending() == []
    assert any("Done (your Yes)" in t for t in said)


def test_no_drops_the_change(cards):
    cf, said = cards
    it = cf.prepare("skill_switch", {"sid": "SK-warcn", "on": False}, "switch off the War Council")
    assert "its code switches too" in it["detail"].lower()
    cf.answer(it["id"], False)
    assert game.cfg()["sector_weights"]["enabled"] is True and cf.pending() == []
    assert any("Not applied (your No)" in t for t in said)
    with pytest.raises(KeyError):
        cf.answer(it["id"], True)                                                    # already answered


def test_every_kind_validates_before_the_card_and_applies_on_yes(cards, monkeypatch):
    cf, _ = cards
    for kind, args in (("skill_create", {"p": {"name": "Gaps", "rules": ["Never chase gaps over 4%."]}}),
                       ("spell_set", {"spell": "brink_ward", "key": "block_pct", "raw": "8"}),
                       ("spell_switch", {"spell": "brink_ward", "on": False})):
        cf.answer(cf.prepare(kind, args, "set the Brink Ward block to 8%")["id"], True)
    assert game.cfg()["brink_ward"] == {"enabled": False, "block_pct": 8.0, "sell_pct": 3.0}
    assert "Gaps" in skills.md(chat=True)
    for kind, args in (("spell_set", {"spell": "brink_ward", "key": "nope", "raw": "1"}),
                       ("spell_switch", {"spell": "no_such", "on": True}),
                       ("skill_edit", {"sid": "SK-none", "p": {"name": "x y z", "rules": ["a"]}}),
                       ("spell_create", {"p": {"name": "No effect"}})):
        with pytest.raises((ValueError, KeyError)):
            cf.prepare(kind, args, "set the Brink Ward block to 8%")
    with pytest.raises(ValueError):
        cf.prepare("spell_switch", {"spell": "iron_purse", "on": False}, "turn off the oath forever")   # stale
    assert cf.pending() == []


def test_a_yes_works_after_the_users_words_get_old(cards, monkeypatch):
    cf, _ = cards
    it = cf.prepare("spell_switch", {"spell": "twilight_exit", "on": False}, "set the Brink Ward block to 8%")
    monkeypatch.setattr(chat, "history", lambda n=None: [])                         # a day later: words gone
    cf.answer(it["id"], True)
    assert game.cfg()["leveraged_exit"]["enabled"] is False


def test_the_fox_cli_only_prepares(cards, capsys):
    cf, _ = cards
    assert skills.main(["switch", "SK-warcn", "off", "switch off the War Council"]) == 0
    assert "NOT applied yet" in capsys.readouterr().out
    assert game.cfg()["sector_weights"]["enabled"] is True and len(cf.pending()) == 1
    assert spells.main(["create", json.dumps({"name": "Late", "refuse": True}), "never let TQQQ go over $3,000"]) == 0
    assert spells._custom() == {} and len(cf.pending()) == 2


def test_the_browser_shows_and_answers_every_kind_of_card(cards, monkeypatch, tmp_path):
    from dreadfox import approvals, settings as st, web
    monkeypatch.setattr(st, "PENDING", tmp_path / "pending.json")
    monkeypatch.setattr(approvals, "F", tmp_path / "loss.json")
    monkeypatch.setattr(chat, "visible", lambda n=60: [])
    monkeypatch.setattr(chat, "hidden_count", lambda: 0)
    monkeypatch.setattr(chat, "busy", lambda: False)
    (tmp_path / "pending.json").write_text(json.dumps([{"id": "S-1", "path": "x.y", "old": 1, "new": 2, "why": "w"}]))
    approvals.request("SQQQ", 3, "Twilight Exit")
    cards[0].prepare("spell_switch", {"spell": "brink_ward", "on": False}, "set the Brink Ward block to 8%")
    v = web.chat_view()
    assert [len(v["proposals"]), len(v["loss"]), len(v["confirm"])] == [1, 1, 1]
    web.act("chat/proposal", {"id": "S-1", "apply": False})
    web.act("chat/loss", {"id": v["loss"][0]["id"], "sell": False})
    web.act("chat/confirm", {"id": v["confirm"][0]["id"], "yes": False})
    v = web.chat_view()
    assert v["proposals"] == v["loss"] == v["confirm"] == []
    assert any("hold" in t for t in cards[1]) and any("Rejected" in t for t in cards[1])
