"""Adding tickers: you and the Fox; tradable when classified surely, otherwise off for review; the Fox's limits."""
import json
import shutil

import pytest

from dreadfox import classify, game, universe


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    f = tmp_path / "config.json"
    shutil.copy(game.CONFIG, f)
    monkeypatch.setattr(game, "CONFIG", f)
    monkeypatch.setattr(game, "STATE", tmp_path)
    monkeypatch.setattr(game, "sync", lambda: {})
    monkeypatch.setattr(universe, "_check_symbols", lambda syms: ([s for s in syms if s != "FAKE"],
                                                                  ["FAKE: not found on Robinhood"] if "FAKE" in syms else []))

    def fake_add(symbols, rh=None):
        c = json.loads(f.read_text())
        rows = []
        for s in symbols:
            conf = s != "ODD"
            c["assets"][s] = {"sectors": ["Technology"], "leveraged": False, "inverse": False, "item_type": "stock",
                              "trades_24h": None, "dividend": False, "enabled": conf, "auto": True}
            rows.append({"symbol": s, "sector": "Technology", "confident": conf, "source": "test"})
        f.write_text(json.dumps(c))
        return rows
    monkeypatch.setattr(classify, "add_to_universe", fake_add)
    import dreadfox.chat as chat, dreadfox.kinds as kinds, dreadfox.bars as bars
    notes = []
    monkeypatch.setattr(chat, "append", lambda role, text, note=False: notes.append(text))
    monkeypatch.setattr(kinds, "refresh_names", lambda syms: {})
    monkeypatch.setattr(bars, "collect", lambda syms=None, tfs=None, mark=True: {})
    return notes


def test_user_adds_and_it_is_tradable(cfg):
    res = universe.add(["tsla", "$ZQXL", "MU", "FAKE"], "I want these", by="user")
    added = {x["symbol"]: x for x in res["added"]}
    assert set(added) == {"TSLA", "ZQXL"} and all(x["tradable"] for x in added.values())
    assert res["already"] == ["MU"] and "FAKE: not found on Robinhood" in res["problems"]
    a = game.cfg()["assets"]["TSLA"]
    assert a["added_by"] == "user" and a["enabled"] and "auto" not in a
    assert "You added" in cfg[-1]


def test_uncertain_classification_comes_in_with_trading_off(cfg):
    res = universe.add(["ODD"], "check", by="user")
    assert res["added"][0]["review"] and not game.cfg()["assets"]["ODD"]["enabled"]


def test_the_fox_needs_a_reason_and_has_no_daily_limit(cfg):
    assert "give a reason" in universe.add(["AAA"], "", by="fox")["problems"][0]
    res = universe.add(["AAA", "BBB", "CCC", "DDD"], "sector rotation into tech", by="fox")
    assert [x["symbol"] for x in res["added"]] == ["AAA", "BBB", "CCC", "DDD"]
    assert not res["problems"]
    assert universe.add(["EEE"], "more", by="fox")["added"]
    assert game.cfg()["assets"]["AAA"]["added_by"] == "fox" and "The Fox added" in cfg[-1]
    assert universe.add(["FFF"], "you may", by="user")["added"]


def test_new_tickers_join_the_owls_hunt(cfg, monkeypatch):
    from dreadfox import warden_study as ws
    monkeypatch.setattr(game, "sync", lambda: {"sheet": {"account": {"positions": []}}})
    universe.add(["NEWA"], "tradable one", by="user")
    universe.add(["ODD"], "uncertain one", by="fox")
    c = json.loads(game.CONFIG.read_text())
    c["assets"]["LHX"]["enabled"] = False                 # one you switched off yourself
    game.CONFIG.write_text(json.dumps(c))
    hunt = ws.symbols("universe")
    assert "NEWA" in hunt and "ODD" in hunt and "LHX" not in hunt


@pytest.fixture
def csvfile(cfg, tmp_path, monkeypatch):
    f = tmp_path / "universe.csv"
    f.write_text("Sector,Ticker,Company_or_Fund,Group,Status\n"
                 "Agriculture,MOS,,stock,Imported\n"
                 "Unclassified,WMT,,stock,Auto - NEEDS REVIEW\n"
                 "Materials,ADM,,stock,Auto\n")
    monkeypatch.setattr(classify, "UNIVERSE", f)
    c = json.loads(game.CONFIG.read_text())
    c["assets"].update({"WMT": {"sectors": ["Unclassified"], "enabled": False, "item_type": "stock"},
                        "ADM": {"sectors": ["Materials"], "enabled": True, "item_type": "stock"},
                        "OFF": {"sectors": ["Materials"], "enabled": False, "item_type": "stock"}})
    game.CONFIG.write_text(json.dumps(c))
    return f


def test_filing_tickers_into_catalogued_sectors(cfg, csvfile):
    assert universe.match_sector("energy oil") == "Energy - Oil" and universe.match_sector("Ethereum") is None
    assert "give a reason" in universe.set_sector(["ADM"], "Agriculture", "", by="fox")["problems"][0]
    assert "no sector called" in universe.set_sector(["ADM"], "Ethereum", "new", by="fox")["problems"][0]
    res = universe.set_sector(["adm", "WMT", "OFF", "NOPE"], "agriculture", "farm names", by="fox")
    assert [x["symbol"] for x in res["moved"]] == ["ADM", "WMT", "OFF"] and "NOPE" in res["problems"][0]
    a = game.cfg()["assets"]
    assert a["ADM"]["sectors"] == ["Agriculture"] and a["WMT"]["sectors"] == ["Agriculture"]
    assert a["WMT"]["enabled"] and not a["OFF"]["enabled"]          # review settled; the user's switch-off stays
    rows = {r["Ticker"]: r for r in classify.universe_rows()}
    assert rows["WMT"]["Sector"] == "Agriculture" and rows["WMT"]["Status"] == "Filed by the Fox"
    assert rows["OFF"]["Sector"] == "Agriculture"                   # a missing row is written
    assert "reviewed: tradable now" in cfg[-1] and "still switched off" in cfg[-1]
