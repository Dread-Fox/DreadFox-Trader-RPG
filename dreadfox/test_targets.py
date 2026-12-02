"""The Fox puts enchanted items to work only on the tickers he is targeting (War Council sectors, his own holdings)."""
import json

import pytest

from dreadfox import gadget_exec, gadgets, raid
from dreadfox.test_gadgets import R, _crowned, _duel, sandbox  # noqa: F401  (the fixture)


@pytest.fixture
def aims(monkeypatch):
    t = {"tickers": {"ABC": "its sector Defense has a War Council budget (76%)"}, "funded": {"Defense": 0.76}}
    monkeypatch.setattr(raid, "targets", lambda: t)
    return t


def test_the_fox_cannot_switch_on_an_item_off_target_but_the_user_can(sandbox, aims):
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    _crowned(g, "ABC")
    _crowned(g, "XYZ")
    gadgets.deploy(g, "ABC", "a target", by="fox")
    with pytest.raises(ValueError, match="XYZ is not a ticker you are targeting now"):
        gadgets.deploy(g, "XYZ", "why not", by="fox")
    with pytest.raises(ValueError, match="not a ticker you are targeting"):
        gadgets.use_skill(g, "QQQ", "fits", by="fox")
    gadgets.deploy(g, "XYZ", "I want it", by="user")                             # the user's switch is not limited
    assert {a["symbol"] for a in gadgets.deployed()} == {"ABC", "XYZ"}
    assert gadgets.off_target() == []                                            # ... nor listed to put away


def test_crowned_off_target_stays_in_the_arsenal_off(sandbox, aims, monkeypatch):
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    _crowned(g, "XYZ", "candidate")
    monkeypatch.setattr(gadgets, "duel", _duel(True))
    res = gadgets.crown_challenger(g, "XYZ", "the rule", by="fox")
    a = gadgets.load()["assign"][gadgets.key(g, "XYZ")]
    assert gadgets.champion("XYZ")["gid"] == g and a["stage"] == "live" and "kept OFF" in res["note"]
    aims["tickers"]["XYZ"] = "you hold 5 shares of your own"                     # becomes a target: he may deploy it
    gadgets.deploy(g, "XYZ", "now a target", by="fox")
    assert gadgets.on_ticker("XYZ")["gid"] == g


def test_items_targets_lists_what_to_put_away(sandbox, aims):
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    b = gadgets.add_recipe({**R, "title": "Blade B", "kind": "item", "exit": {"time_stop_bars": 9}})
    for s in ("XYZ", "QQQ"):
        _crowned(g, s, "deployed")
    _crowned(b, "ABC")
    gadgets.crown("ABC", b)
    d = gadgets.load()
    d["assign"][gadgets.key(g, "QQQ")]["deployed"] = {"by": "user"}                 # the user switched it on: leave it
    gadgets.save(d)
    assert [x["symbol"] for x in gadgets.off_target()] == ["XYZ"]
    md = gadgets.targets_md()
    assert "Defense 76%" in md and f"items recall {g} XYZ" in md and "QQQ" not in md.split("## Put away")[1].split("##")[0]
    assert f"items deploy {b} ABC" in md                                        # a target whose champion is OFF
    rows = {t["symbol"]: t for r in gadgets.catalog() for t in r["tickers"]}
    assert rows["ABC"]["target"] is True and "Defense" in rows["ABC"]["target_why"] and rows["XYZ"]["target"] is False


def test_unknown_targets_hold_nothing_back(sandbox):
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    _crowned(g, "XYZ")
    gadgets.deploy(g, "XYZ", "no council yet", by="fox")                          # raid.targets() is None in tests
    assert gadgets.off_target() == [] and gadgets.catalog()[0]["tickers"][0]["target"] is None


def test_targets_are_funded_sectors_and_shares_of_his_own(tmp_path, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(raid, "MARKET", tmp_path / "m.json")
    monkeypatch.setattr(raid, "STATE", tmp_path)
    (tmp_path / "m.json").write_text(json.dumps({"market": {}}))
    (tmp_path / "account.json").write_text(json.dumps({"cash": 100, "positions": [
        {"symbol": "OWN", "qty": 10, "price": 5}, {"symbol": "ITEM", "qty": 4, "price": 5},
        {"symbol": "USER", "qty": 50, "price": 5}]}))
    monkeypatch.setattr(raid, "council_report", lambda c, mk, acct: {"sectors": {"Defense": {"weight": 0.8},
                                                                                 "Mining": {"weight": 0}}})
    monkeypatch.setattr(gadget_exec, "open_trades", lambda: [{"gid": "G-1", "symbol": "ITEM", "qty": 4}])
    from dreadfox import acquired                                                # his journal: OWN and the item's ITEM
    monkeypatch.setattr(acquired, "fox_lots", lambda journal=None: {"OWN": {"Fox Classic": 10}, "ITEM": {"item": 4}})
    sec = {"LMT": "Defense", "GOLD": "Mining", "OWN": "Mining", "ITEM": "Mining", "USER": "Mining"}
    monkeypatch.setattr(raid.game, "cfg", lambda: {"assets": {"LMT": {}, "GOLD": {}}})
    monkeypatch.setattr(raid.game, "asset_info", lambda s, c=None: {"sector": sec[s]})
    t = raid.targets()
    assert set(t["tickers"]) == {"LMT", "OWN"} and t["funded"] == {"Defense": 0.8}   # ITEM's shares are the item's,
    #                                                                                 USER's are the user's
    assert "10 shares of your own" in t["tickers"]["OWN"]
