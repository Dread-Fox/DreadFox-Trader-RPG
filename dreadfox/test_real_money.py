"""The user's rule for the Warden's lab runs: replayed in real dollars (today's item size, whole shares, costs, a
trade still open at the last price), a strategy that made money and more than the champion goes to the Fox's forge."""
import json

from dreadfox import backtest, gadgets, workshop
from dreadfox.test_gadgets import sandbox  # noqa: F401


def test_dollars_in_whole_shares_with_the_open_trade_at_the_last_price():
    m = {"trade_list": [{"px_in": 40.0, "ret_pct": 10.0, "layers": 1},       # 3 shares x $40 x 10% = $12
                        {"px_in": 150.0, "ret_pct": 50.0, "layers": 1}],     # over the budget: never bought
         "open": {"px_in": 50.0, "unrealized_pct": -20.0, "layers": 1}}      # 2 shares x $50 x -20% = -$20
    r = backtest.dollars(m, 138.0)
    assert r == {"dollars": -8.0, "closed": 12.0, "open": -20.0, "budget": 138.0, "trades": 1, "open_shares": 2}


def test_layers_split_the_budget():
    m = {"trade_list": [{"px_in": 10.0, "ret_pct": 10.0, "layers": 2}], "open": None}
    assert backtest.dollars(m, 100.0, layers=2)["closed"] == 10.0             # 5 shares a layer x 2 x $10 x 10%


def _du(ch, cp):
    return {"challenger": {"full": {"real": {"dollars": ch, "budget": 100.0, "trades": 3}}},
            "champion": {"full": {"real": {"dollars": cp, "trades": 1}}} if cp is not None else None}


def test_it_must_make_money_and_more_than_the_champion():
    assert gadgets.real_money(_du(30.0, 0.0))["beats"]
    assert not gadgets.real_money(_du(30.0, 31.0))["beats"]
    assert not gadgets.real_money(_du(-5.0, -20.0))["beats"]                 # losing less is not making money
    assert gadgets.real_money(_du(5.0, None))["beats"]                       # no champion result: it made money
    assert gadgets.real_money({"challenger": {"full": {}}}) is None


def test_a_warden_lab_run_that_makes_more_is_handed_to_the_forge(sandbox, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("dreadfox.warden_study.forge_proposals", lambda: False)
    workshop.LAB.mkdir(parents=True)
    rec = {"id": "L-1", "symbol": "ABC", "recipe": {"tf": "5m", "entry": [], "exit": {}}, "tf": "5m", "by": "warden",
           "ts": "2026-12-08T03:00:00+00:00", "score": 6.6, "oos": -31.5, "beats": False, "trades": 25,
           "real": {"budget": 138.0, "beats": True, "challenger": {"dollars": 32.0}, "champion": {"dollars": 0.0}}}
    (workshop.LAB / "L-1.json").write_text(json.dumps(rec))
    (workshop.LAB / "L-2.json").write_text(json.dumps({**rec, "id": "L-2", "real": {**rec["real"], "beats": False}}))
    (workshop.LAB / "L-3.json").write_text(json.dumps({**rec, "id": "L-3", "by": "user"}))
    (workshop.LAB / "L-4.json").write_text(json.dumps({**rec, "id": "L-4", "ts": "2026-12-07T00:00:00+00:00"}))
    monkeypatch.setattr(workshop, "stats", lambda r, s: {})
    out = workshop.auto_handoff("2026-12-08T02:59:00+00:00")
    assert len(out) == 1 and "handed to the Fox" in out[0]
    bps = workshop.blueprints()
    assert [b["lab"] for b in bps] == ["L-1"] and "real-money rule" in bps[0]["comment"]
    assert workshop.auto_handoff("2026-12-08T02:59:00+00:00") == []          # never twice
