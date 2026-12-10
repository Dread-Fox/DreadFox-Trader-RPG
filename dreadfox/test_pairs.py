"""Inverse pairs (the user's design, 2026-12-09): the exposure ceiling split evenly across active pairs, the Fox's
bull/bear split (bull-leaning pairs start 60/40), items sized from their ticker's share x conviction (at most 4x
between weakest and strongest), the Fox's own buys x the probability he gives them; no limit on open item trades."""
import json

import pytest

from dreadfox import gadgets, pairs

C = {"exposure": {"max_total_invested_pct": 300.0}, "sizing": {"position_pct_of_hp": 20.0},
     "pair_trading": {"enabled": True, "default_bull_pct": {"bull": 60.0, "neutral": 50.0},
                      "conviction_mult": [0.5, 2.0], "fox_prob_mult": [0.5, 2.0],
                      "pairs": [{"bull": "TQQQ", "bear": "SQQQ", "lean": "bull"},
                                {"bull": "UCO", "bear": "SCO", "lean": "neutral"},
                                {"bull": "AGQ", "bear": "ZSL", "lean": "bull"}]}}
ACCT = {"cash": 0.0, "positions": [{"symbol": "SQQQ", "qty": 10, "price": 50.0},
                                   {"symbol": "GDX", "qty": 15, "price": 100.0}]}     # $2,000 -> ceiling $6,000


@pytest.fixture
def sb(tmp_path, monkeypatch):
    monkeypatch.setattr(pairs, "SPLITS", tmp_path / "splits.json")
    monkeypatch.setattr(pairs.game, "cfg", lambda: C)
    monkeypatch.setattr(pairs.game, "append", lambda *a, **k: None)
    monkeypatch.setattr(pairs, "_account", lambda: ACCT)
    monkeypatch.setattr(gadgets, "RETEST", tmp_path / "retest.json")
    return tmp_path


def test_the_ceiling_is_split_evenly_across_active_pairs_and_bull_leaning_pairs_start_60_40(sb):
    on = {"TQQQ", "SQQQ", "UCO", "SCO", "AGQ"}                        # ZSL off: AGQ/ZSL not active
    assert [p["bull"] for p in pairs.active(C, on)] == ["TQQQ", "UCO"]
    t = pairs.allocation("TQQQ", ACCT, C, on)
    s = pairs.allocation("SQQQ", ACCT, C, on)
    assert t["dollars"] == 1800 and s["dollars"] == 1200 and s["held"] == 500 and s["room"] == 700   # $3,000 per pair
    assert pairs.allocation("UCO", ACCT, C, on)["dollars"] == 1500                                    # neutral: 50/50
    assert pairs.allocation("AGQ", ACCT, C, on) is None


def test_the_fox_sets_a_split_with_a_reason(sb):
    on = {"TQQQ", "SQQQ"}
    pairs.set_split("TQQQ", 75, "Fed cut, Nasdaq trend up", by="fox")
    assert pairs.allocation("TQQQ", ACCT, C, on)["dollars"] == 4500 and pairs.allocation("SQQQ", ACCT, C, on)["dollars"] == 1500
    with pytest.raises(ValueError):
        pairs.set_split("SQQQ", 40, "x")                                   # the bull side names the pair
    with pytest.raises(ValueError):
        pairs.set_split("TQQQ", 120, "x")
    with pytest.raises(ValueError):
        pairs.set_split("TQQQ", 50, " ")                                   # a reason is required


def test_conviction_rewards_evidence_within_4x(sb):
    (sb / "retest.json").write_text(json.dumps({"rows": {
        "G-big|TQQQ": {"trades": 60, "win": 95, "oos": 20, "oos_trades": 20, "dd": 5},
        "G-thin|TQQQ": {"trades": 3, "win": 60, "oos": -8, "oos_trades": 1, "dd": 50}}}))
    hi, _ = pairs.conviction("G-big", "TQQQ")
    lo, _ = pairs.conviction("G-thin", "TQQQ")
    assert hi > 0.8 and lo < 0.3 and pairs.conviction("G-none", "TQQQ")[0] == 0.5
    m_hi, m_lo = pairs._mult(hi, [0.5, 2.0]), pairs._mult(lo, [0.5, 2.0])
    assert 0.5 <= m_lo < m_hi <= 2.0


def test_item_buys_on_a_pair_size_from_the_tickers_share(sb, monkeypatch):
    monkeypatch.setattr(pairs, "_on_tickers", lambda: {"TQQQ", "SQQQ"})
    monkeypatch.setattr(pairs, "conviction", lambda g, s: (1.0, "strong"))
    d, why = pairs.item_dollars("G-1", "TQQQ", layers=2)
    assert d == pytest.approx(6000 * 0.6 / 2)                              # full conviction: its share, per layer
    monkeypatch.setattr(pairs, "conviction", lambda g, s: (0.0, "weak"))
    assert pairs.item_dollars("G-1", "TQQQ")[0] == pytest.approx(6000 * 0.6 * 0.25)   # weakest: a quarter
    monkeypatch.setattr(pairs, "conviction", lambda g, s: (1.0, "strong"))
    assert pairs.item_dollars("G-1", "SQQQ")[0] == pytest.approx(6000 * 0.4 - 500)   # never past the room left


def test_other_item_buys_scale_the_base_size_by_conviction(sb, monkeypatch):
    monkeypatch.setattr(pairs, "_on_tickers", lambda: set())
    monkeypatch.setattr(gadgets, "cfg", lambda: {"pct_of_hp": 5.0})
    monkeypatch.setattr(pairs, "conviction", lambda g, s: (1.0, "strong"))
    assert pairs.item_dollars("G-1", "GDX", hp=10000)[0] == pytest.approx(1000)       # 5% x2
    monkeypatch.setattr(pairs, "conviction", lambda g, s: (0.0, "weak"))
    assert pairs.item_dollars("G-1", "GDX", hp=10000)[0] == pytest.approx(250)        # 5% x0.5


def test_the_fox_sizes_by_his_probability(sb, monkeypatch):
    monkeypatch.setattr(pairs, "_on_tickers", lambda: {"TQQQ", "SQQQ"})
    monkeypatch.setattr(pairs.game, "sync", lambda: {"sheet": {"hp": 2000}})
    assert pairs.fox_dollars("GDX", 50)["dollars"] == pytest.approx(400 * 0.5)       # 20% of HP x0.5
    assert pairs.fox_dollars("GDX", 95)["dollars"] == pytest.approx(400 * 2.0)
    assert pairs.fox_dollars("TQQQ", 90)["dollars"] == pytest.approx(3600)          # all of its share (one pair: the whole ceiling)
    assert pairs.fox_dollars("TQQQ", 50)["dollars"] == pytest.approx(3600 / 4)


def test_no_limit_on_open_item_trades():
    from dreadfox import gadget_exec
    import inspect
    assert "max_open" not in inspect.getsource(gadget_exec) and "max_open" not in gadgets.cfg()
