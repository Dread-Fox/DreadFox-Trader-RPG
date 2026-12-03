"""Spells (code, switched by their real settings) and skills (prompt layers the user confirms)."""
import json
import sqlite3
import time
from datetime import datetime

import uuid

import pytest

from dreadfox import game, raid, skills, spells, wards


@pytest.fixture
def sk(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "F", tmp_path / "skills.json")
    monkeypatch.setattr(skills, "HERE", tmp_path)
    db = sqlite3.connect(str(tmp_path / "memory.db"))
    db.execute("CREATE TABLE items(id TEXT)")
    db.execute("INSERT INTO items VALUES('P-0001'), ('L-0002')")
    db.commit()
    monkeypatch.setattr(skills, "_tell", lambda t: None)
    monkeypatch.setattr(game, "append", lambda *a, **k: None)
    monkeypatch.setattr(spells, "md", lambda c=None: "Spells on: ...", raising=False)
    return skills


USER = {"name": "Never chase gaps", "rules": ["Never buy a ticker that gapped up more than 4% today."],
        "directions": ["Prefer entries after the first hour."], "scope": {"sessions": ["preclose"]},
        "source": "user", "user_words": "don't chase big gaps", "why": "the user said so"}


def test_a_proposal_does_nothing_until_the_user_confirms(sk):
    s = sk.propose(USER)
    assert s["status"] == "proposed" and "Never chase gaps" not in sk.md("preclose")
    sk.confirm(s["id"])
    text = sk.md("preclose")
    assert "Never chase gaps" in text and "Never buy a ticker that gapped" in text and s["id"] in text
    assert "Never chase gaps" not in sk.md("open")                  # scoped to preclose
    assert "Never chase gaps" in sk.md(chat=True)                   # chat sees every active skill
    sk.switch(s["id"], False)
    assert "Never chase gaps" not in sk.md("preclose")


@pytest.mark.parametrize("bad, msg", [
    ({**USER, "rules": [], "directions": []}, "at least one"),
    ({**USER, "user_words": ""}, "quote the user's words"),
    ({**USER, "source": "memory", "evidence": []}, "cite the memory ids"),
    ({**USER, "source": "memory", "evidence": ["P-0001", "P-9999"]}, "not in your memory: P-9999"),
    ({**USER, "source": "dream"}, "source must be"),
    ({**USER, "name": "x"}, "name"),
])
def test_proposals_are_checked(sk, bad, msg):
    with pytest.raises(ValueError, match=msg):
        sk.propose(bad)


def test_rank_revise_and_delete(sk):
    a = sk.confirm(sk.propose(USER)["id"])
    b = sk.confirm(sk.propose({**USER, "name": "From memory", "source": "memory", "evidence": ["P-0001"],
                               "scope": {}})["id"])
    assert [x["id"] for x in sk.ranked(statuses=("active",))] == [a["id"], b["id"]]
    sk.move(b["id"], -1)
    assert [x["id"] for x in sk.ranked(statuses=("active",))] == [b["id"], a["id"]]
    r = sk.revise(a["id"], {**USER, "rules": ["Never buy after a 6% gap."]})
    sk.confirm(r["id"])
    act = sk.ranked(statuses=("active",))
    assert [x["id"] for x in act] == [b["id"], r["id"]] and act[1]["rank"] == 2     # takes the old one's place
    assert next(x for x in sk.load()["skills"] if x["id"] == a["id"])["status"] == "replaced"
    sk.delete(b["id"])
    assert [x["rank"] for x in sk.ranked(statuses=("active",))] == [1]
    with pytest.raises(ValueError):
        sk.confirm(a["id"])


def test_orders_record_the_skills_in_their_reason():
    assert skills.tags("dip buy [skills: SK-1a2b3, SK-9f00a]") == ["SK-1a2b3", "SK-9f00a"]
    assert skills.tags("no skill here") == []


def test_every_spell_reads_its_real_switch():
    c = json.loads(json.dumps(game.cfg()))
    assert all(r["on"] in (True, False) for r in spells.listing(c))
    c["patience"]["enabled"] = False
    assert not spells.is_on("patience_stops", c) and spells.is_on("iron_purse", c)


def test_war_council_off_leaves_only_the_exposure_ceiling():
    c = {"assets": {"AAA": {"sectors": ["Tech"], "enabled": True}, "BBB": {"sectors": ["Gold"], "enabled": True}},
         "sector_weights": {"enabled": False}, "exposure": {"max_total_invested_pct": 100}, "elements": {}}
    acct = {"cash": 1000.0, "positions": [{"symbol": "AAA", "qty": 1, "price": 100.0}]}
    rep = raid.council_report(c, {}, acct)
    assert rep["budgets"]["Tech"]["weight"] == 1.0 and rep["budgets"]["Gold"]["room"] == 1100.0


def test_daily_loss_ward_off_stops_blocking(monkeypatch, tmp_path):
    today = datetime.now(wards.ET).date().isoformat()
    monkeypatch.setattr(wards, "_load", lambda: {"t": time.time(), "brink": "ok", "day_halt": today,
                                                 "day_change_pct": -6})
    on = {"daily_loss_limit": {"enabled": True}}
    monkeypatch.setattr(game, "cfg", lambda: on)
    assert "daily loss limit" in wards.blocking()
    on["daily_loss_limit"]["enabled"] = False
    assert wards.blocking() is None


def test_war_council_and_dip_hunter_are_builtin_skills_backed_by_code(sk, monkeypatch, tmp_path):
    import json
    assert not {"war_council", "dip_hunter", "market_scanner", "hunters_patience", "quick_strikes", "tide_harvest",
                "windfall"} & set(spells.SPELLS)
    cfg = {"strategy": {"enabled": True}, "sector_weights": {"enabled": True}}
    monkeypatch.setattr(game, "cfg", lambda: json.loads(json.dumps(cfg)))
    monkeypatch.setattr(game, "CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(game, "STATE", tmp_path)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    d = {"skills": [{"id": "SK-dipht", "name": "Dip Hunter", "rules": ["x"], "directions": [], "augmentations": [],
                     "scope": {}, "source": "user", "user_words": "w", "status": "active", "rank": 1,
                     "builtin": True, "backed_by": "strategy.enabled"}]}
    skills.save(d)
    skills.switch("SK-dipht", False)                       # off writes the code's switch
    written = json.loads((tmp_path / "config.json").read_text())
    assert written["strategy"]["enabled"] is False
    with pytest.raises(ValueError, match="built-in"):
        skills.delete("SK-dipht")
    cfg["strategy"]["enabled"] = False                     # the skill follows the setting
    assert skills.load()["skills"][0]["status"] == "off"
    assert "strategy.enabled" in skills.backed_paths()


def test_spell_suggestions_wait_for_the_users_review(monkeypatch, tmp_path):
    monkeypatch.setattr(spells, "SUG", tmp_path / "sug.json")
    told = []
    monkeypatch.setattr(spells, "_tell", told.append)          # never the real chat
    good = {"name": "Earnings Ward", "kind": "guard", "when": "a ticker reports earnings within 5 trading days",
            "does": "the broker refuses new buys of it", "source": "user", "user_words": "never buy before earnings"}
    for bad, msg in [({**good, "does": ""}, "does"), ({**good, "kind": "magic"}, "kind"),
                     ({**good, "source": "user", "user_words": ""}, "quote"), ({**good, "name": "Brink Ward"}, "already")]:
        with pytest.raises(ValueError, match=msg):
            spells.suggest(bad)
    sg = spells.suggest(good)
    assert told and "Control → Spells" in told[0]
    assert sg["status"] == "waiting" and "Earnings Ward" not in [r["name"] for r in spells.listing()]
    spells.review(sg["id"], "approve")
    with pytest.raises(ValueError, match="not waiting"):
        spells.review(sg["id"], "reject")
    with pytest.raises(ValueError, match="write its code first"):
        spells.mark_built(sg["id"], "earnings_ward")
    for _ in range(spells.MAX_WAITING):
        spells.suggest({**good, "name": "Another " + uuid.uuid4().hex[:4]})
    with pytest.raises(ValueError, match="already wait"):
        spells.suggest({**good, "name": "One too many"})
    spells.review(sg["id"], "delete")
    assert sg["id"] not in [x["id"] for x in spells.suggestions()]


def test_hall_of_fame_keeps_the_best_finds_for_good(monkeypatch, tmp_path):
    from dreadfox import workshop, gadgets
    monkeypatch.setattr(workshop, "BLUEPRINTS", tmp_path / "blueprints.json")   # the hall lives beside it
    monkeypatch.setattr(workshop, "_hall_from_items", lambda: [])
    monkeypatch.setattr(gadgets, "load", lambda: {"assign": {}, "recipes": {}})
    monkeypatch.setattr(gadgets, "champions", lambda: {})
    monkeypatch.setattr(gadgets, "evidence_bar", lambda tf=None: (5.0, 10, 3))

    def bp(i, sym, score, champ, tf="1h", trades=12, oos=4, beats=True, rule=1):
        return {"id": f"B-{i}-{sym}", "symbol": sym, "title": f"T{i}", "tf": tf, "day": f"2026-12-0{i}",
                "score": score, "champion_score": champ, "trades": trades, "oos_trades": oos, "beats": beats,
                "status": "new", "recipe": {"tf": tf, "entry": rule}, "stats": {}}
    first = [bp(1, "AAA", 50, 10), bp(1, "BBB", 90, 0, beats=False), bp(1, "CCC", 30, 0, trades=3),
             bp(1, "DDD", 40, 0, tf="1d")]
    monkeypatch.setattr(workshop, "blueprints", lambda *a, **k: first)
    workshop.hall_update(first)
    monkeypatch.setattr(workshop, "blueprints", lambda *a, **k: [])      # pruned from the blueprint window
    workshop.hall_update([bp(2, "AAA", 45, 10)])                            # same strategy re-found, worse
    rows = workshop.hall()
    assert [(e["symbol"], e["edge"]) for e in rows] == [("AAA", 40), ("DDD", 40)] or \
        [(e["symbol"], e["edge"]) for e in rows] == [("DDD", 40), ("AAA", 40)]
    assert next(e for e in rows if e["symbol"] == "AAA")["found"] == "2026-12-01"   # first found, best kept
    assert [e["symbol"] for e in workshop.hall(tf="1h")] == ["AAA"]
