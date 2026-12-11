"""Packs: a blank install takes in another install's spells, skills and enchanted items, all switched off."""
import json
import shutil

import pytest

from dreadfox import classify, control_panel as cp, game, gadgets, pack, skills


@pytest.fixture
def install(tmp_path, monkeypatch):
    """A blank install (dreadfox/defaults) in tmp_path, every file the pack reads or writes redirected there."""
    def make(name):
        d = tmp_path / name
        (d / "state" / "warden").mkdir(parents=True)
        for f in game.OWN_FILES:
            shutil.copyfile(game.DEFAULTS / f, d / f)
        return d

    def use(d):
        monkeypatch.setattr(game, "CONFIG", d / "config.json")
        monkeypatch.setattr(cp, "CONFIG", d / "config.json")
        monkeypatch.setattr(cp, "CHANGES", d / "state" / "changes.jsonl")
        monkeypatch.setattr(game, "STATE", d / "state")
        monkeypatch.setattr(skills, "F", d / "skills.json")
        monkeypatch.setattr(gadgets, "LIB", d / "state" / "gadgets.json")
        monkeypatch.setattr(gadgets, "CHAMPS", d / "state" / "warden" / "champions.json")
        monkeypatch.setattr(classify, "UNIVERSE", d / "universe.csv")
    monkeypatch.setattr(game, "sync", lambda: None)
    monkeypatch.setattr(game, "append", lambda *a, **k: None)
    return make, use


def _mine(d):
    """The owner's install: a spell, skills, an ON item, a crowned OFF item, a retired one, their tickers."""
    c = json.loads((d / "config.json").read_text())
    c["assets"] = {"SQQQ": {"sectors": ["Technology"], "enabled": True, "leveraged": True},
                   "NOC": {"sectors": ["Defense"], "enabled": True}, "XYZ": {"sectors": ["Other"], "enabled": True}}
    c["custom_spells"] = {"CS-1": {"name": "Example Stop Ladder", "kind": "action", "enabled": True, "tickers": ["NOC"]}}
    c["pair_trading"]["pairs"] = [{"bull": "TQQQ", "bear": "SQQQ"}]
    (d / "config.json").write_text(json.dumps(c))
    (d / "skills.json").write_text(json.dumps({"skills": [
        {"id": "SK-1", "name": "War Council", "status": "active", "builtin": True, "backed_by": "sector_weights.enabled"},
        {"id": "SK-2", "name": "Old Dip Hunter", "status": "replaced"},
        {"id": "SK-3", "name": "Example Pair Doctrine", "status": "proposed"}]}))
    (d / "universe.csv").write_text("Sector,Ticker,Company_or_Fund,Group,Status\nTechnology,SQQQ,ProShares,Lev,mine\n"
                                    "Defense,NOC,Northrop,Defense,mine\nOther,XYZ,Xyz,Other,mine\n")
    (d / "state" / "gadgets.json").write_text(json.dumps({
        "recipes": {"G-1": {"recipe": {"title": "Hex of the Ascending Shadow"}}, "G-2": {"recipe": {"title": "Talisman"}},
                    "G-3": {"recipe": {"title": "Retired Axe"}}},
        "assign": {"G-1|SQQQ": {"gid": "G-1", "symbol": "SQQQ", "stage": "deployed", "deployed": {"by": "fox"},
                                "backtest": {"score": 89}},
                   "G-2|NOC": {"gid": "G-2", "symbol": "NOC", "stage": "live"},
                   "G-3|XYZ": {"gid": "G-3", "symbol": "XYZ", "stage": "retired"}}}))
    (d / "state" / "warden" / "champions.json").write_text(json.dumps({"SQQQ": {"gid": "G-1"}, "XYZ": {"gid": "G-3"}}))


def test_the_repo_ships_blank():
    c = json.loads((game.DEFAULTS / "config.json").read_text())
    assert c["assets"] == {} and c["custom_spells"] == {} and c["pair_trading"]["pairs"] == []
    assert c["starting_grounds"] == {} and "intraday" not in c["sessions"]
    assert json.loads((game.DEFAULTS / "skills.json").read_text()) == {"skills": []}
    assert (game.DEFAULTS / "universe.csv").read_text().count("\n") == 1          # the header only


def test_a_new_install_gets_the_blank_files(tmp_path, monkeypatch):
    monkeypatch.setattr(game, "HERE", tmp_path)
    (tmp_path / "config.json").write_text("{\"mine\": 1}")
    assert sorted(game.ensure_files()) == ["skills.json", "spell_suggestions.json", "universe.csv"]
    assert (tmp_path / "config.json").read_text() == "{\"mine\": 1}"              # an existing file is never replaced
    assert game.ensure_files() == []


def test_a_pack_arrives_switched_off_and_never_overwrites(install, tmp_path):
    make, use = install
    mine, friend = make("mine"), make("friend")
    _mine(mine)
    use(mine)
    out = pack.export(tmp_path / "p.json")
    assert out["spells"] == ["Example Stop Ladder"] and out["skills"] == ["War Council", "Example Pair Doctrine"]
    assert out["tickers"] == ["NOC", "SQQQ"]                                      # XYZ only had a retired item
    assert pack.summary(pack.read(str(tmp_path / "p.json")))["pairs"] == ["TQQQ/SQQQ"]

    use(friend)
    r = pack.import_(str(tmp_path / "p.json"))
    c = game.cfg()
    assert set(c["assets"]) == {"NOC", "SQQQ"} and not any(a["enabled"] for a in c["assets"].values())
    assert c["custom_spells"]["CS-1"]["enabled"] is False
    assert c["pair_trading"]["pairs"] == [{"bull": "TQQQ", "bear": "SQQQ"}]
    assert [s["status"] for s in skills.load()["skills"]] == ["off", "off"]
    lib = gadgets.load()
    assert {a["stage"] for a in lib["assign"].values()} == {"live"} and gadgets.deployed() == []
    assert all(a.get("user_off") for a in lib["assign"].values())                 # only the user switches them on
    with pytest.raises(ValueError, match="switched OFF by the user"):
        gadgets.deploy("G-1", "SQQQ", "fox wants it", by="fox")
    assert gadgets.champions() == {"SQQQ": {"gid": "G-1"}}
    assert "SQQQ" in (friend / "universe.csv").read_text()
    assert len(r["added"]["items"]) == 2

    c["custom_spells"]["CS-1"]["enabled"] = True                                 # the friend switched it on
    (friend / "config.json").write_text(json.dumps(c))
    r2 = pack.import_(str(tmp_path / "p.json"))
    assert not any(r2["added"].values()) and game.cfg()["custom_spells"]["CS-1"]["enabled"] is True


def test_not_a_pack_is_refused(tmp_path):
    f = tmp_path / "x.json"
    f.write_text(json.dumps({"assets": {}}))
    with pytest.raises(ValueError, match="not a DreadFox pack"):
        pack.read(str(f))
