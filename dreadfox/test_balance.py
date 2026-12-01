"""The Fox's preferred balance (sector mix): guidance only."""
import pytest

from dreadfox import balance

KNOWN = ["Defense", "Income", "Metals - Gold", "Technology"]


def test_parse_normalises_and_matches_names():
    assert balance.parse("income=40, Defense=40, tech=20", KNOWN) == {"Income": 40.0, "Defense": 40.0, "Technology": 20.0}
    assert balance.parse("Defense=1, Income=1", KNOWN) == {"Defense": 50.0, "Income": 50.0}     # normalised to 100


def test_parse_refuses_unknown_sectors_and_bad_values():
    with pytest.raises(ValueError, match="unknown sector"):
        balance.parse("Crypto Moon=50", KNOWN)
    with pytest.raises(ValueError, match="Sector=percent"):
        balance.parse("Defense 50", KNOWN)
    with pytest.raises(ValueError, match="negative"):
        balance.parse("Defense=-5, Income=10", KNOWN)


def test_setting_needs_a_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(balance, "FILE", tmp_path / "pb.json")
    monkeypatch.setattr(balance, "sectors", lambda c=None: KNOWN)
    events = []
    monkeypatch.setattr(balance.game, "append", lambda ev, **k: events.append((ev, k)))
    with pytest.raises(ValueError, match="reason"):
        balance.set_preferred("Defense=50, Income=50", "  ")
    r = balance.set_preferred("Defense=50, Income=50", "defense leads on 1w and 3m", by="fox")
    assert r["targets"] == {"Defense": 50.0, "Income": 50.0} and balance.load()["by"] == "fox"
    assert events and events[0][0] == "preferred_balance"
