"""An item that opened a position keeps it until its own sell rules close it: the Fox can't switch it off, retire,
replace, dethrone, take over or sell its shares before then (the user can)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from dreadfox import gadget_exec, gadgets
from dreadfox.test_gadgets import R, FakeBroker, _crowned, bars_from, sandbox  # noqa: F401  (sandbox: a fixture)


def _open(tmp_path, monkeypatch, g, sym="ABC", qty=5):
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    (tmp_path / "exec.json").write_text(json.dumps({gadgets.key(g, sym): {"trade": {
        "trade_id": "R-1", "qty": qty, "entry": 100.0, "peak": 100.0, "bars": 2, "opened": "2026-12-07T15:00:00Z",
        "layers": [{"trade_id": "R-1", "qty": qty, "entry": 100.0, "bar": 0}]}}}))


def test_the_fox_cannot_switch_off_or_retire_an_item_with_an_open_trade(sandbox, tmp_path, monkeypatch):  # noqa: F811
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    _crowned(g, "ABC", "deployed")
    _open(tmp_path, monkeypatch, g)
    for fn, what in ((gadgets.recall, "switched off"), (gadgets.retire, "retired")):
        with pytest.raises(ValueError, match=f"open trade.*can't be {what}"):
            fn(g, "ABC", "weak", by="fox")
    assert gadgets.on_ticker("ABC")["gid"] == g
    with pytest.raises(ValueError, match="open trade"):
        gadgets.recall(g, "ABC", by="rule")
    out = gadgets.switch_item(g, False, "weak", by="fox")             # the overall switch reports it, skips it
    assert out["changed"] == [] and "open trade" in out["skipped"][0]["why"]
    gadgets.recall(g, "ABC", "my call", by="user")                    # the user may
    assert gadgets.on_ticker("ABC") is None


def test_no_replacing_or_dethroning_while_the_trade_is_open(sandbox, tmp_path, monkeypatch):  # noqa: F811
    a = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    b = gadgets.add_recipe({**R, "title": "Blade B", "kind": "item", "exit": {"time_stop_bars": 9}})
    _crowned(a, "ABC", "deployed")
    _crowned(b, "ABC")
    gadgets.crown("ABC", a)
    _open(tmp_path, monkeypatch, a)
    with pytest.raises(ValueError, match="can't be switched off"):
        gadgets.deploy(b, "ABC", "better", by="fox", replace=True)
    with pytest.raises(ValueError, match="can't be dethroned"):
        gadgets.dethrone("ABC", "deep backtest loss", by="rule")
    monkeypatch.setattr(gadgets, "duel", lambda rec, sym: {"beats": True})
    with pytest.raises(ValueError, match="can't be replaced"):
        gadgets.crown_challenger(b, "ABC", "better", by="fox")
    assert gadgets.on_ticker("ABC")["gid"] == a and gadgets.champion("ABC")["gid"] == a


def test_only_the_user_can_take_over_an_open_item_trade(sandbox, tmp_path, monkeypatch):  # noqa: F811
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    _crowned(g, "ABC", "deployed")
    _open(tmp_path, monkeypatch, g)
    for fn in (gadget_exec.takeover, gadget_exec.release):
        with pytest.raises(ValueError, match="can't be taken over"):
            fn(g, "ABC", "mine now", by="fox")
    monkeypatch.setattr("dreadfox.chat.append", lambda *a, **k: None)
    assert "now the Fox's to manage" in gadget_exec.takeover(g, "ABC", "handed over", by="user")


def test_the_fox_cannot_sell_an_open_item_trades_shares(tmp_path, monkeypatch):
    from rh_individual import broker
    monkeypatch.setattr(broker, "limits", lambda: {"allowlist": ["ABC"], "sell_scope": "fox_only"})
    monkeypatch.setattr(broker, "positions", lambda: {"ABC": 12})
    monkeypatch.setattr(broker, "fox_holdings", lambda: {"ABC": 12})       # the item's 5 are in his journal too
    monkeypatch.setattr(broker, "KILL_SWITCH", tmp_path / "KILL")
    monkeypatch.setattr(broker, "HERE", tmp_path / "rh")
    st = tmp_path / "exec.json"
    st.write_text(json.dumps({"G-aaaaaa|ABC": {"trade": {"qty": 5}}}))
    monkeypatch.setattr(broker, "ITEM_STATE", st)
    assert broker._guard("ABC", "sell", 7, 100.0)                          # his own 7: fine
    with pytest.raises(broker.GuardError, match="5 belong to an open enchanted-item trade"):
        broker._guard("ABC", "sell", 8, 100.0)
    for who in ("item", "ward", "user"):
        with broker.selling_as(who):
            assert broker._guard("ABC", "sell", 12, 100.0)
    with pytest.raises(broker.GuardError):                                 # the context ends with the block
        broker._guard("ABC", "sell", 12, 100.0)


def test_an_item_switched_off_keeps_running_its_sell_rules(sandbox, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    closed = []
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: closed.append(why))
    sell_rule = {"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 104}
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": "<", "right": 100}],
                            "exit": {"exit_on": [sell_rule]}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "ABC")] = {"gid": g, "symbol": "ABC", "stage": "deployed"}
    gadgets.save(d)
    days = {"v": None}
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": days["v"]})
    monkeypatch.setattr(gadget_exec.game, "sync", lambda: {"sheet": {"hp": 10000}})
    import dreadfox.raid as raid
    monkeypatch.setattr(raid, "record_open", lambda *a, **k: "R-1")
    import dreadfox.wards as wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    b, held = FakeBroker(), {}
    now = datetime(2024, 6, 3, 14, 35, tzinfo=timezone.utc)

    def day(n, last):
        days["v"] = bars_from([100.0] * 99 + [last], start="2024-01-01")
        gadget_exec.tick(b, held, {"ABC": {"price": last}}, log=lambda m: None, now=now + timedelta(days=n))
        held["ABC"] = {"qty": sum(q if s == "buy" else -q for s, _, q in b.orders)}

    day(0, 99.0)
    assert b.orders == [("buy", "ABC", 5)]
    gadgets.recall(g, "ABC", "my call", by="user")                    # OFF, with its trade still open
    day(1, 102.0)                                                      # its sell rule doesn't hold yet
    assert len(b.orders) == 1
    day(2, 105.0)                                                      # the sell rule holds: decided at the close
    day(3, 105.5)                                                      # ...and sold at the next look
    assert b.orders[-1] == ("sell", "ABC", 5) and closed
    day(4, 98.0)                                                       # OFF: no new buy
    assert b.orders[-1] == ("sell", "ABC", 5)
