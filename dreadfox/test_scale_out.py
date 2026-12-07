"""Scaling out (scale_out_on pieces on their own ATR trails), the ATR period, and the chat message limit."""
from datetime import datetime, timedelta, timezone

import pytest

from dreadfox import backtest, gadget_exec, gadgets, recipes
from dreadfox.test_gadgets import FakeBroker, bars_from, sandbox  # noqa: F401  (sandbox is a fixture)
from dreadfox.test_logic_blocks import C, CL, _daily, _run

# flat at 100, up to 120, then back down
PATH = [100.0] * 70 + [100 + 2 * k for k in range(1, 11)] + [120 - k for k in range(1, 30)]


def test_recipes_without_scale_out_are_unchanged():
    r = recipes.validate({"tf": "1d", "entry": [C(CL, "<", 101)], "exit": {"target_pct": 5}})
    assert not any(k.startswith("scale_out") or k == "atr_period" for k in r["exit"])
    r14 = recipes.validate({"tf": "1d", "entry": [C(CL, "<", 101)], "exit": {"target_pct": 5, "atr_period": 14}})
    assert recipes.gid(r14) == recipes.gid(r)                         # the default period changes no id


def test_scale_out_validation():
    r = recipes.validate({"tf": "1d", "entry": [C(CL, "<", 101)],
                          "exit": {"scale_out_on": [C(CL, ">", 110)], "scale_out_pct": 300, "atr_period": 10}})
    e = r["exit"]
    assert e["scale_out_pct"] == 100 and e["scale_out_trail_atr"] == 1.0 and e["atr_period"] == 10
    assert "scale out" in recipes.describe(r) and "ATR(10)" in recipes.describe(r)
    assert any(role == "Scale out" for role, *_ in recipes.parts(r))
    with pytest.raises(ValueError, match="can't be combined"):
        recipes.validate({"tf": "1d", "entry": [C(CL, "<", 101)],
                          "exit": {"scale_out_on": [C(CL, ">", 110)], "max_layers": 2}})
    assert "scale_out_on" in recipes.catalog()


def test_pieces_sell_the_whole_position_on_their_own():
    m = _run({"tf": "1d", "entry": [C(CL, "<", 101)],
              "exit": {"scale_out_on": [C(CL, ">", 110)], "scale_out_pct": 25, "scale_out_trail_atr": 0}}, PATH)
    t = m["trade_list"][0]
    assert t["why"] == "scale-out pieces" and t["pieces"] == 4
    # the first four closes above 110 (112, 114, 116, 118) each place a piece; each sells at the next open
    assert t["px_out"] == pytest.approx((114 + 116 + 118 + 120) / 4)
    assert t["ret_pct"] == pytest.approx((t["px_out"] / 100 - 1) * 100, abs=0.01)


def test_a_full_exit_sells_what_the_pieces_left():
    m = _run({"tf": "1d", "entry": [C(CL, "<", 101)],
              "exit": {"scale_out_on": [C(CL, ">", 119)], "scale_out_pct": 25, "scale_out_trail_atr": 0,
                       "exit_on": [{"block": "armed", "arm": [C(CL, ">", 115)], "then": [C(CL, "<", 112)]}]}},
             PATH)
    t = m["trade_list"][0]
    assert t["why"] == "exit signal (after 1 scale-out piece)" and t["pieces"] == 1
    # one piece at 119 (the open after the close of 120), the other three quarters at 110 (after the close of 111)
    assert t["px_out"] == pytest.approx(0.25 * 119 + 0.75 * 110)


def test_a_piece_trails_its_high_by_its_frozen_atr():
    r = recipes.validate({"tf": "1d", "entry": [C(CL, "<", 101)],
                          "exit": {"scale_out_on": [C(CL, ">", 110)], "scale_out_pct": 100,
                                   "scale_out_trail_atr": 2}})
    bars = _daily(PATH)
    m = backtest.run(r, {"1d": bars}, oath=False, cost_bps=0)
    t = m["trade_list"][0]
    i_set = next(i for i, b in enumerate(bars) if b["close"] > 110)    # the piece is placed at this close
    atr = recipes.Series(bars, "1d").atr(14)[i_set]
    hh = max(b["high"] for b in bars[i_set:t["i_out"]])
    assert t["why"] == "scale-out pieces" and t["px_out"] == pytest.approx(min(bars[t["i_out"]]["open"], hh - 2 * atr))


def test_the_live_watcher_sells_pieces_and_closes_with_the_last(sandbox, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    closed, partial = [], []
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: closed.append(why))
    monkeypatch.setattr(gadget_exec.game, "append", lambda ev, **k: partial.append((ev, k)))
    g = gadgets.add_recipe({"entry": [C(CL, "<", 100)],
                            "exit": {"target_pct": 50, "scale_out_on": [C(CL, ">", 105)], "scale_out_pct": 50,
                                     "scale_out_trail_atr": 1}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "ABC")] = {"gid": g, "symbol": "ABC", "stage": "deployed"}
    gadgets.save(d)
    days = {"v": None}
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": days["v"]})
    monkeypatch.setattr(gadget_exec.game, "sync", lambda: {"sheet": {"hp": 20000}})
    import dreadfox.raid as raid
    monkeypatch.setattr(raid, "record_open", lambda *a, **k: "R-1")
    import dreadfox.wards as wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    b, held = FakeBroker(), {}
    now = datetime(2024, 6, 3, 14, 35, tzinfo=timezone.utc)

    def day(n, last, price):
        days["v"] = bars_from([100.0] * 99 + [last], start="2024-01-01")
        gadget_exec.tick(b, held, {"ABC": {"price": price}}, log=lambda m: None, now=now + timedelta(days=n))
        held["ABC"] = {"qty": sum(q if s == "buy" else -q for s, _, q in b.orders)}

    def trade():
        return gadget_exec._load()[gadgets.key(g, "ABC")].get("trade")

    day(0, 99.0, 99.0)
    assert b.orders == [("buy", "ABC", 10)] and trade()["atr"] > 0
    day(1, 106.0, 106.0)                                          # the scale-out rule holds: a piece of 5
    pc = trade()["pieces"]
    assert len(b.orders) == 1 and [x["qty"] for x in pc] == [5]
    stop = pc[0]["hh"] - pc[0]["atr"]
    assert stop > 100.5                                           # above the Oath floor in this test
    day(2, 106.0, stop - 0.01)                                    # the piece's trail is hit: sell 5
    assert b.orders[-1] == ("sell", "ABC", 5) and partial[-1][0] == "partial" and not closed
    tr = trade()
    assert tr["qty"] == 5 and [x["qty"] for x in tr["pieces"]] == [5]   # the rule still holds: the rest is a piece
    p2 = tr["pieces"][0]
    assert p2["hh"] - p2["atr"] > 100.5
    day(3, 106.0, p2["hh"] + 2)                                   # a new high lifts the trail: no sale
    p2 = trade()["pieces"][0]
    assert len(b.orders) == 2 and p2["hh"] == pytest.approx(106 * 1.01 + 2)
    day(4, 106.0, p2["hh"] - p2["atr"] - 0.01)                    # the last piece's trail is hit: sold, trade closed
    assert b.orders[-1] == ("sell", "ABC", 5) and trade() is None and len(closed) == 1


def test_a_message_too_long_is_refused_whole():
    from dreadfox import chat, warden_chat
    for mod in (chat, warden_chat):
        with pytest.raises(ValueError, match="too long"):
            mod.send("x" * (mod.MAX_MESSAGE + 1))
    assert warden_chat.MAX_MESSAGE >= 20000
