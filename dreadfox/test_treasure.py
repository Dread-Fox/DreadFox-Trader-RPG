"""The Treasure Map (dreadfox/treasure.py): the search's conditions must be exactly what the backtester trades, it
must find a strategy whose trades were planted as arrows, and its scoring must respect holding periods."""
import math
import random

import numpy as np
import pytest

from dreadfox import backtest, recipes, treasure


def _bars(n=520, seed=7):
    rnd = random.Random(seed)
    out, px = [], 100.0
    for k in range(n):
        drift = 0.0012 * math.sin(k / 37)                     # waves, so oscillators swing
        o = px
        c = max(5.0, o * (1 + drift + rnd.gauss(0, 0.018)))
        h, l = max(o, c) * (1 + abs(rnd.gauss(0, 0.006))), min(o, c) * (1 - abs(rnd.gauss(0, 0.006)))
        y, m, d = 2022 + k // 252, 1 + (k % 252) // 21, 1 + k % 21
        out.append({"date": f"{y}-{m:02d}-{d:02d}", "open": o, "high": h, "low": l, "close": c,
                    "volume": 1e6 * (1 + rnd.random())})
        px = c
    return out


@pytest.fixture
def tmp_treasure(tmp_path, monkeypatch):
    monkeypatch.setattr(treasure, "DIR", tmp_path / "treasure")
    data = {"1d": _bars()}
    monkeypatch.setattr(backtest, "data_for", lambda sym, tfs=None: data)
    monkeypatch.setattr(backtest, "settings", lambda: {"oath": True, "min_lock_pct": 0.5, "cost_bps": 5,
                                                       "trade_hours": "regular", "ext_cost_bps": 10})
    return data


def test_every_condition_is_exactly_what_the_backtester_checks(tmp_treasure):
    lib = treasure.Library(tmp_treasure, "1d").build()
    A = lib.matrix()
    assert len(lib.conds) > 1500
    for k, c in enumerate(lib.conds):
        recipes._cond(c, "1d")                                 # a valid recipe block
        ref = np.array([lib.ms.check(c, i) for i in range(lib.n)])
        assert (ref == A[k]).all(), treasure.text(c)


def test_holding_periods_and_scoring():
    h = treasure.holding([10, 40], [20, 50], 60, tol=1)
    assert h[12:18].all() and not h[25:38].any() and h[42:48].all()
    assert not treasure.holding([10], [], 60, 1).any()           # no sells: never "holding"
    T = treasure.Target([10, 30], 60, tol=1, lo=0, hi=59)
    X = np.zeros((3, 60), dtype=bool)
    X[0, [9, 29]] = True                                      # fills at 10 and 30: perfect
    X[1, [9, 29, 45]] = True                                  # one extra signal: precision 2/3
    X[2, 9] = True                                            # half the arrows
    f, rec, prec, tot, dist = T.score(X)
    assert f[0] == 1.0 and rec[1] == 1.0 and abs(prec[1] - 2 / 3) < 1e-9 and rec[2] == 0.5
    ign = np.zeros(60, dtype=bool)
    ign[40:50] = True                                         # the extra signal falls while already holding
    f2 = treasure.Target([10, 30], 60, 1, 0, 59, ign).score(X)[0]
    assert f2[1] == 1.0


def test_it_finds_a_planted_strategy(tmp_treasure):
    secret = recipes.validate({"tf": "1d", "entry": [
        {"block": "compare", "left": {"ind": "rsi", "period": 3}, "op": "<", "right": 20},
        {"block": "compare", "left": {"ind": "close"}, "op": ">", "right": {"ind": "sma", "period": 50}}],
        "exit": {"exit_on": [{"block": "compare", "left": {"ind": "rsi", "period": 3}, "op": ">", "right": 80}]}})
    st = backtest.settings()
    m = backtest.run(secret, tmp_treasure, start=60, oath=st["oath"], min_lock_pct=st["min_lock_pct"],
                     cost_bps=st["cost_bps"])
    bars = tmp_treasure["1d"]
    assert len(m["trade_list"]) >= 6
    treasure.save_marks("ZZZ", "1d", [bars[t["i_in"]]["date"] for t in m["trade_list"]],
                        [bars[t["i_out"]]["date"] for t in m["trade_list"]])
    res = treasure.search("ZZZ", "1d", budget_s=8, tol=1, log=lambda *a: None)
    assert res["tested"] > 100_000
    best = res["strategies"][0]
    assert best["match"] >= 0.9, best
    assert res["buy_rules"][0]["match"] >= 0.9
    assert treasure.status("ZZZ", "1d")["state"] == "done"


def test_saving_a_fit_makes_a_lab_run(tmp_treasure, tmp_path, monkeypatch):
    from dreadfox import workshop
    bars = tmp_treasure["1d"]
    treasure.save_marks("ZZZ", "1d", [bars[i]["date"] for i in (100, 200, 300, 400)],
                        [bars[i]["date"] for i in (130, 230, 330, 430)])
    treasure.search("ZZZ", "1d", budget_s=3, tol=2, log=lambda *a: None)
    saved = {}
    monkeypatch.setattr(workshop, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(workshop, "_lab_save", lambda sym, out, by, data=None: saved.update(sym=sym, **out) or {"id": "L-1", "symbol": sym, "score": 1, "champion_score": 2, "beats": False})
    sent = []
    from dreadfox import warden_chat
    monkeypatch.setattr(warden_chat, "send", lambda m: sent.append(m))
    rec = treasure.save("ZZZ", "1d", 1)
    assert rec["id"] == "L-1" and "propose L-1" in sent[0] and "sent to the Warden" in treasure.saved_message(rec)
    assert saved["sym"] == "ZZZ" and saved["families"] == ["treasure map"]
    assert recipes.validate(saved["recipe"])["entry"]
    with pytest.raises(ValueError):
        treasure.save("ZZZ", "1d", 99)


def test_arrows_snap_to_bars_and_need_three_buys(tmp_treasure):
    bars = tmp_treasure["1d"]
    m = treasure.save_marks("ZZZ", "1d", [bars[100]["date"], bars[100]["date"], "2022-01-01"], [])
    assert m["buys"][0] == bars[0]["date"] and len(m["buys"]) == 2      # duplicates go, unknown dates snap
    with pytest.raises(ValueError, match="at least 3 buys"):
        treasure.search("ZZZ", "1d", budget_s=1)


def test_your_arrows_as_trades():
    bars = [{"date": f"d{i}", "open": 100.0 + i, "high": 0, "low": 0, "close": 100.0 + i} for i in range(50)]
    o = treasure.trades_of(bars, [5, 8, 30], [10, 20, 25], cost_bps=0, min_lock_pct=0.5)
    # 5 opens, 8 is unused (already holding), 10 closes, 20 unused (out), 25 unused (out), 30 stays open
    assert o["count"] == 1 and o["unused"] == 3 and o["open"]["i_in"] == 30
    t = o["trades"][0]
    assert (t["px_in"], t["px_out"], t["bars"]) == (105.0, 110.0, 5) and abs(t["ret_pct"] - 4.76) < 0.01
    assert o["open"]["unrealized_pct"] == round((149 / 130 - 1) * 100, 2)
    lo = treasure.trades_of(bars[::-1], [5], [10], cost_bps=0)             # falling prices: sold below cost
    assert lo["below_cost"] == 1 and lo["trades"][0]["ret_pct"] < 0


def test_live_feedback_while_marking(tmp_treasure):
    bars = tmp_treasure["1d"]
    d = lambda xs: [bars[i]["date"] for i in xs]
    r = treasure.live("ZZZ", "1d", d([100, 200, 300]), d([150, 250]))
    assert r["outcome"]["count"] == 2 and r["outcome"]["open"]
    assert r["buy_fit"] and r["buy_fit"][0]["arrows"] == 3 and r["sell_fit"][0]["arrows"] == 2
    assert all(0 <= x["match"] <= 1 for x in r["buy_fit"])
    assert treasure.live("ZZZ", "1d", [], [])["outcome"]["count"] == 0      # nothing marked: no fit, no error


def test_around_the_clock_charts(tmp_treasure, monkeypatch):
    reg = tmp_treasure["1d"]
    ext = []
    from datetime import datetime, timedelta
    t0 = datetime(2026, 1, 5)
    for k, b in enumerate(_bars(700, seed=3)):                 # 5-minute bars around the clock (UTC)
        t = t0 + timedelta(minutes=5 * k)
        ext.append({**b, "date": t.strftime("%Y-%m-%dT%H:%M:00Z"), "rth": 14 * 60 + 30 <= t.hour * 60 + t.minute < 21 * 60})
    data = {"1d": reg, "5m": [b for b in ext if b["rth"]], "24h:5m": ext, "meta:all_day": True}
    monkeypatch.setattr(backtest, "data_for", lambda sym, tfs=None: data)
    monkeypatch.setattr(backtest, "settings", lambda: {"oath": True, "min_lock_pct": 0.5, "cost_bps": 5,
                                                       "trade_hours": "24h", "ext_cost_bps": 10})
    c = treasure.chart("ZZZ", "24h:5m")
    assert "24h:5m" in c["tfs"] and len(c["dates"]) == 700 and len(c["ext"]) == sum(not b["rth"] for b in ext) > 300
    assert treasure.split_tf("24h:5m") == ("24h", "5m") and treasure.marks_file("Z", "24h:5m").name == "Z_24h-5m.marks.json"
    bars = ext
    treasure.save_marks("ZZZ", "24h:5m", [bars[i]["date"] for i in (100, 250, 400, 550)],
                        [bars[i]["date"] for i in (130, 280, 430, 580)])
    res = treasure.search("ZZZ", "24h:5m", budget_s=2, tol=2, log=lambda *a: None)
    r = res["strategies"][0]["recipe"]
    assert res["hours"] == "24h" and r["session"] == "24h" and r["hours"] == "24h" and r["tf"] == "5m"
