"""The Inventory's live charts of the active enchanted items: every indicator and rule an item runs on, each rule's
state bar by bar (the same Multi.check the item watcher uses), the backtest's trades and the live trade's levels."""
import math
from datetime import date, timedelta

import pytest

from dreadfox import backtest, gadget_exec, gadgets, item_chart, recipes


def _bars(n=320):
    out, d = [], date(2025, 6, 2)
    for i in range(n):
        while d.weekday() >= 5:
            d += timedelta(days=1)
        c = 100 + 12 * math.sin(i / 9) + i * 0.05
        out.append({"date": d.isoformat(), "open": c - 0.4, "high": c + 1.2, "low": c - 1.3, "close": c,
                    "volume": 1_000_000 + 50_000 * (i % 7)})
        d += timedelta(days=1)
    return out


REC = recipes.validate({
    "name": "Test Blade", "tf": "1d",
    "entry": [{"block": "compare", "left": {"ind": "rsi", "period": 5}, "op": "<", "right": 45},
              {"block": "any", "of": [{"block": "price_above_ema", "period": 50},
                                      {"block": "compare", "left": {"ind": "close"}, "op": ">",
                                       "right": {"ind": "sma", "period": 20}}]},
              {"block": "rsi_below", "period": 5, "level": 60}],
    "exit": {"target_pct": 4, "stop_pct": 3, "exit_on": [{"block": "compare", "left": {"ind": "rsi", "period": 5},
                                                          "op": ">", "right": 70}]}})


@pytest.fixture
def item(monkeypatch):
    bars = _bars()
    item_chart._CACHE.clear()
    monkeypatch.setattr(gadgets, "load", lambda: {"recipes": {"G-test": {"recipe": REC}}, "assign": {}})
    monkeypatch.setattr(backtest, "data_for", lambda sym, tfs=None: {"1d": bars})
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, now, cache: {"1d": bars})
    monkeypatch.setattr(gadget_exec, "open_trades", lambda: [{"gid": "G-test", "symbol": "TEST", "qty": 5,
                                                              "entry": 100.0, "bars": 3, "peak": 104.0,
                                                              "pending_exit": None}])
    return bars


def test_every_rule_and_indicator_is_charted(item):
    v = item_chart.chart("G-test", "test", 200)
    assert v["symbol"] == "TEST" and len(v["labels"]) == 200 and v["labels"][-1] == item[-1]["date"]
    assert [c["role"] for c in v["conditions"]] == ["Entry 1", "Entry 2", "Entry 3", "Exit signal"]
    names = [o["name"] for o in v["overlays"]]
    assert "ema(50)" in names and "sma(20)" in names                    # price-scale: over the price
    rsi = next(p for p in v["panes"] if any(s["name"] == "rsi(5)" for s in p["series"]))
    assert {45.0, 60.0, 70.0} <= set(rsi["levels"])                      # every rule's threshold on its pane
    assert len([s for p in v["panes"] for s in p["series"] if s["name"] == "rsi(5)"]) >= 1


def test_states_are_the_watchers_own_checks(item):
    v = item_chart.chart("G-test", "TEST", 200)
    ms = backtest.series_for({"1d": item}, REC, "1d", "regular")
    lo = len(item) - 200
    for k, c in enumerate(REC["entry"]):
        assert v["conditions"][k]["states"] == [ms.check(c, i) for i in range(lo, len(item))]
    assert v["entry"] == [ms.entry(REC, i) for i in range(lo, len(item))]
    assert v["live"]["entry_now"] == ms.entry(REC, len(item) - 1)
    assert any(v["entry"]) and not all(v["entry"])
    assert "rsi(5)" in v["conditions"][0]["live"] and "< 45" in v["conditions"][0]["live"]
    assert v["conditions"][1]["live"].startswith("any of: [") and ("✓" in v["conditions"][1]["live"]
                                                                  or "✗" in v["conditions"][1]["live"])


def test_backtest_trades_and_the_live_trade(item):
    v = item_chart.chart("G-test", "TEST", 200)
    assert v["marks"] and all(0 <= m["i"] < 200 for m in v["marks"])
    assert {m["kind"] for m in v["marks"]} == {"buy", "sell"}
    names = [ln["name"] for ln in v["lines"]]
    assert names[0] == "bought 100.00" and any(n.startswith("target +4") for n in names) \
        and any(n.startswith("stop -3") for n in names)
    tgt = next(ln for ln in v["lines"] if ln["name"].startswith("target"))
    assert tgt["px"] == pytest.approx(104.0)


def test_unknown_item_and_short_history(item, monkeypatch):
    with pytest.raises(KeyError):
        item_chart.chart("G-nope", "TEST")
    item_chart._CACHE.clear()
    monkeypatch.setattr(backtest, "data_for", lambda sym, tfs=None: {"1d": item[:40]})
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, now, cache: {"1d": item[:40]})
    with pytest.raises(ValueError):
        item_chart.chart("G-test", "TEST")


def test_named_blocks_map_to_their_indicators():
    rs, ls = item_chart.refs({"block": "rsi_below", "period": 7, "level": 25})
    assert rs[0]["ind"] == "rsi" and rs[0]["period"] == 7 and ls == [25]
    rs, _ = item_chart.refs({"block": "ema_cross_up", "fast": 5, "slow": 30})
    assert [r["period"] for r in rs] == [5, 30]
    rs, _ = item_chart.refs({"block": "pivot_bounce", "period": 1, "style": 0, "session": 1})
    assert [r["ind"] for r in rs] == ["pivot_p", "pivot_r1", "pivot_s1"]
    assert item_chart.refs({"block": "inside_day"}) == ([], [])
