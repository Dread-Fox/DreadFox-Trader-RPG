"""Gadgets: recipes, indicators, honest multi-timeframe backtests, evolution, the workshop, the pipeline
(candidate -> paper -> live -> deployed) and the gadget watcher."""
import json
import random
from datetime import date, datetime, timedelta, timezone

import pytest

from dreadfox import backtest, evolve, gadget_exec, gadgets, game, indicators, kinds, recipes, ta, workshop


def bars_from(closes, start="2024-01-01", spread=0.01):
    d0 = date.fromisoformat(start)
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append({"date": (d0 + timedelta(days=i)).isoformat(), "open": o, "high": max(o, c) * (1 + spread),
                    "low": min(o, c) * (1 - spread), "close": c, "volume": 1000.0 + i})
        prev = c
    return out


def intraday(closes, start="2024-01-02T14:30:00Z", minutes=60, per_day=7):
    t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        d, k = divmod(i, per_day)
        t = t0 + timedelta(days=d, minutes=k * minutes)
        out.append({"date": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "open": prev, "high": max(prev, c), "low": min(prev, c),
                    "close": c, "volume": 500.0})
        prev = c
    return out


R = {"name": "t", "entry": [{"block": "down_days", "days": 3}], "exit": {"target_pct": 5, "time_stop_bars": 5}}


# ---------------- recipes ----------------

def test_validate_rejects_and_clamps():
    with pytest.raises(ValueError):
        recipes.validate({"entry": [{"block": "magic"}], "exit": {"target_pct": 5}})
    with pytest.raises(ValueError):
        recipes.validate({"entry": [{"block": "compare", "left": {"ind": "nope"}, "op": "<", "right": 1}],
                          "exit": {"target_pct": 5}})
    with pytest.raises(ValueError):                       # a 1d recipe may not read finer 1h bars
        recipes.validate({"tf": "1d", "entry": [{"block": "compare", "tf": "1h", "left": {"ind": "rsi"}, "op": "<",
                                                 "right": 30}], "exit": {"target_pct": 5}})
    with pytest.raises(ValueError):                       # no way out
        recipes.validate({"entry": [{"block": "inside_day"}], "exit": {}})
    r = recipes.validate({"entry": [{"block": "compare", "left": {"ind": "rsi", "period": 999}, "op": "<", "right": 30}],
                          "exit": {"target_pct": 500, "time_stop_days": 7}})
    assert r["entry"][0]["left"]["period"] == 50 and r["exit"]["target_pct"] == 100 and r["exit"]["time_stop_bars"] == 7


def test_gid_ignores_names():
    a = recipes.validate({**R, "name": "one", "title": "Warp Axe", "kind": "item"})
    b = recipes.validate({**R, "name": "two"})
    assert recipes.gid(a) == recipes.gid(b) and a["title"] == "Warp Axe"


# ---------------- indicators ----------------

def test_indicators_match_the_reference_code():
    rnd = random.Random(3)
    closes, x = [], 100.0
    for _ in range(300):
        x *= 1 + rnd.uniform(-0.03, 0.031)
        closes.append(round(x, 2))
    b = bars_from(closes)
    S = recipes.Series(b)
    assert S.ind({"ind": "rsi", "period": 14})[-1] == pytest.approx(indicators.rsi(closes, 14), rel=1e-6)
    assert S.ind({"ind": "adx", "period": 14})[-1] == pytest.approx(indicators.adx(b, 14), rel=1e-6)
    assert S.ind({"ind": "supertrend", "period": 10, "mult": 3.0})[-1] == indicators.supertrend(b, 10, 3.0)["direction"]
    assert S.ind({"ind": "macd_hist", "fast": 12, "slow": 26, "signal": 9})[-1] == pytest.approx(
        indicators.macd_hist(closes), rel=1e-6)
    for name in ta.IND:                                    # every indicator runs and has the right length
        ps = {k: df for k, (_, _, df, _) in ta.IND[name][0].items()}
        v = S.ind({"ind": name, **ps})
        assert len(v) == len(b) and any(x is not None for x in v), name


# ---------------- backtests ----------------

def test_fill_is_next_open_and_target_exit():
    closes = [100.0] * 70 + [99, 98, 97] + [97, 99, 103, 104, 104]
    bars = bars_from(closes, spread=0.0)
    m = backtest.run(recipes.validate(R), bars, oath=True, cost_bps=0)
    t = m["trade_list"][0]
    assert t["in"] == bars[73]["date"] and t["why"] == "target" and t["ret_pct"] == pytest.approx(5.0, abs=0.01)


def test_oath_never_sells_below_cost():
    closes = [100.0] * 70 + [99, 98, 97] + [90, 85, 80, 80, 80, 80, 80, 80]
    r = recipes.validate({"entry": [{"block": "down_days", "days": 3}], "exit": {"stop_pct": 3, "time_stop_bars": 2}})
    oath = backtest.run(r, bars_from(closes, spread=0.0), oath=True, cost_bps=0)
    assert oath["trades"] == 0 and oath["open"]["unrealized_pct"] < -10
    blood = backtest.run(r, bars_from(closes, spread=0.0), oath=False, cost_bps=0)
    assert blood["trade_list"][0]["ret_pct"] < 0


def test_no_lookahead_on_the_last_bar():
    bars = bars_from([100.0] * 70 + [99, 98, 97, 120], spread=0.0)
    a = backtest.run(recipes.validate(R), bars[:-1], cost_bps=0)
    assert a["trades"] == 0 and a["open"] is None


def test_coarser_timeframe_only_sees_closed_bars():
    """A 1h recipe reading 1d bars must not see the day's bar until that day has closed."""
    days = bars_from([100.0] * 10, start="2024-01-02")
    hours = intraday([100.0] * 70)
    ms = recipes.Multi({"1h": hours, "1d": days}, "1h")
    for i, b in enumerate(hours):
        j = ms.idx("1d", i)
        end = recipes._epoch(b["date"], "1h")
        assert j is None or recipes._epoch(days[j]["date"], "1d") <= end     # that day had closed
        if j is not None and days[j]["date"] == b["date"][:10]:
            assert end >= recipes._epoch(days[j]["date"], "1d")              # only from the close on


def test_intraday_flat_by_the_close():
    closes = [100.0] * 70 + [99, 98, 97, 98, 98.5, 99, 101, 101.5, 102, 102, 102, 102, 102, 102]
    r = recipes.validate({"tf": "1h", "entry": [{"block": "down_days", "days": 3}], "exit": {"flat_eod": True}})
    m = backtest.run(r, {"1h": intraday(closes)}, oath=True, cost_bps=0)
    assert m["trades"] >= 1 and all(t["why"] == "flat by the close" for t in m["trade_list"])


# ---------------- evolution ----------------

def test_evolution_improves_and_is_reproducible():
    rnd = random.Random(7)
    closes, x = [], 100.0
    for i in range(500):
        x *= 1 + rnd.uniform(-0.025, 0.026) + (0.01 if i % 40 < 3 else 0)
        closes.append(x)
    data = {"1d": bars_from(closes)}
    a = evolve.evolve(data, evolve.Seed(["rsi", "bollinger"], "1d"), rnd=random.Random(1), budget_s=20)
    b = evolve.evolve(data, evolve.Seed(["rsi", "bollinger"], "1d"), rnd=random.Random(1), budget_s=20)
    assert a["recipe"] == b["recipe"]
    log = a["fitness_by_generation"]
    assert log == sorted(log)                               # elitism: the best never gets worse
    assert a["evaluated"] > 100


def test_unknown_family_is_refused():
    with pytest.raises(ValueError):
        evolve.Seed(["astrology"], "1d")


# ---------------- workshop + pipeline ----------------

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(workshop, "DIR", tmp_path / "hunts")
    monkeypatch.setattr(workshop, "CURRENT", tmp_path / "cur.json")
    monkeypatch.setattr(workshop, "EVENTS", tmp_path / "events.jsonl")
    monkeypatch.setattr(workshop, "LAB", tmp_path / "lab")
    monkeypatch.setattr(workshop, "BLUEPRINTS", tmp_path / "blueprints.json")    # never the real line-up
    monkeypatch.setattr(gadgets, "live_budget", lambda sym: 0.0)                 # no dollar replay unless a test asks
    monkeypatch.setattr(gadgets, "LIB", tmp_path / "g.json")
    monkeypatch.setattr(gadgets, "CHAMPS", tmp_path / "champs.json")
    monkeypatch.setattr(gadgets, "NOTES", tmp_path / "notes.json")
    monkeypatch.setattr(gadgets, "RETEST", tmp_path / "retest.json")
    journal = []
    monkeypatch.setattr(gadgets.game, "append", lambda ev, **k: journal.append((ev, k)))
    monkeypatch.setattr(backtest, "settings", lambda: {"oath": True, "min_lock_pct": 0.5, "cost_bps": 0})
    # the War Council's room is not what these tests are about (test_council_limits.py is): no limit here
    monkeypatch.setattr(gadget_exec, "_budget", lambda sym, dollars, px, cache: (dollars, None))
    monkeypatch.setattr(gadget_exec, "_weight_mult", lambda sym, cache, cfg: (1.0, ""))   # and sizes as built
    from dreadfox import raid
    monkeypatch.setattr(raid, "open_raids", lambda: [])          # never the real journal's adopted lots
    from dreadfox import pairs
    monkeypatch.setattr(pairs, "allocation", lambda *a, **k: None)          # no real account / pairs
    monkeypatch.setattr(pairs, "conviction", lambda g, s: (1 / 3, ""))      # x1.0: sizes as built
    rnd = random.Random(11)
    closes, x = [], 100.0
    for i in range(600):
        x *= 1 + rnd.uniform(-0.02, 0.021)
        closes.append(x)
    data = {"1d": bars_from(closes)}
    monkeypatch.setattr(backtest, "data_for", lambda sym, tfs=None: data)
    return journal


def test_owl_submits_blueprints_and_never_makes_gadgets(sandbox, monkeypatch):
    monkeypatch.setattr(workshop, "BLUEPRINTS", workshop.DIR.parent / "bp.json")
    workshop.CURRENT.write_text(json.dumps({"day": "2030-01-02", "tickers": ["ABC"]}))
    monkeypatch.setenv("DREADFOX_WORKSHOP_SOURCE", "owl")
    assert "1d" in workshop.briefing()
    assert "try 1/3" in workshop.do_evolve("ABC", ["rsi", "ma"], "1d")
    assert "too little history" in workshop.do_evolve("ABC", ["rsi"], "5m")
    msg = workshop.submit("ABC", "Warp Axe of Chaos", "rides the rebounds; few trades so far")
    assert "Warp Axe of Chaos (" in msg and "handed to the Fox as blueprint B-2030-01-02-ABC" in msg
    assert workshop.delivered("2030-01-02") == {"ABC"}
    bp = workshop.blueprints("ABC")[0]
    assert bp["title"] == "Warp Axe of Chaos" and bp["kind"] in kinds.KINDS and bp["trades"] >= 0
    assert "already done" in workshop.do_evolve("ABC", ["rsi"], "1d")
    assert gadgets.load()["assign"] == {}                  # the owl never creates gadgets
    assert workshop.blueprints("ABC")[0]["status"] == "new"


def _duel(beats, trades=12, oos_trades=4, score=20.0, oos=3.0, champ=8.0):
    res = {"challenger": {"full": {"score": score, "trades": trades}, "out_of_sample": {"score": oos, "trades": oos_trades}},
           "champion": {"full": {"score": champ}, "out_of_sample": {"score": 1.0}}}
    return lambda r, sym, data=None, st=None, champ_cache=None: {**res, "beats": beats}


def test_fox_crowns_a_blueprint_only_with_backtest_evidence(sandbox, monkeypatch):
    journal = sandbox
    monkeypatch.setattr(workshop, "BLUEPRINTS", workshop.DIR.parent / "bp.json")
    workshop.CURRENT.write_text(json.dumps({"day": "2030-01-02", "tickers": ["ABC"]}))
    monkeypatch.setenv("DREADFOX_WORKSHOP_SOURCE", "owl")
    workshop.do_evolve("ABC", ["rsi", "ma"], "1d")
    workshop.submit("ABC", "Tidewarden's Lantern", "buys the dips of a rising tide")
    monkeypatch.setenv("DREADFOX_WORKSHOP_SOURCE", "fox")
    monkeypatch.setattr(gadgets, "duel", _duel(False, trades=7, oos_trades=1))
    with pytest.raises(ValueError, match="7/10 trades; 1/3 out-of-sample trades"):
        workshop.crown("B-2030-01-02-ABC", "ABC", "looks strong", by="fox")      # refused, with what is missing
    assert gadgets.champion("ABC")["gid"] == "classic" and not gadgets.deployed()
    monkeypatch.setattr(gadgets, "duel", _duel(True))
    out = workshop.crown("B-2030-01-02-ABC", "ABC", "best evidence in the line-up", by="fox")
    assert "Tidewarden's Lantern (" in out and "champion and deployed" in out
    g = gadgets.champion("ABC")["gid"]
    assert gadgets.title(g) == "Tidewarden's Lantern"                         # keeps the owl's name
    a = gadgets.load()["assign"][gadgets.key(g, "ABC")]
    assert a["stage"] == "deployed" and "paper" not in a and a["crowned"]["by"] == "fox"
    assert workshop.blueprints("ABC")[0]["status"] == "crowned"
    grads = [k for e, k in journal if e == "gadget_graduated"]
    assert grads and grads[-1]["blueprint"] == "B-2030-01-02-ABC"             # the owl gets the credit
    # a better one replaces it: the old champion item is recalled, not left trading
    g2 = gadgets.add_recipe({**R, "title": "Second Lantern", "kind": "item"})
    gadgets.add_candidate(g2, "ABC", _duel(True)(None, "ABC"), "test")
    assert [x["gid"] for x in gadgets.challengers()] == [g2]
    gadgets.crown_challenger(g2, "ABC", "even better", by="fox")
    d = gadgets.load()
    assert d["assign"][gadgets.key(g, "ABC")]["stage"] == "live"
    assert [x["gid"] for x in gadgets.deployed()] == [g2] and gadgets.champion("ABC")["gid"] == g2
    gadgets.recall(g2, "ABC", "news")
    gadgets.retire(g2, "ABC", "done")
    assert gadgets.champion("ABC")["gid"] == "classic"    # the crown goes back to Fox Classic


def test_shortfall_names_every_missing_piece(monkeypatch):
    monkeypatch.setattr(gadgets, "evidence_bar", lambda tf=None: (5.0, 10, 3))
    res = _duel(False, trades=12, oos_trades=4, score=10, oos=-1, champ=8)(None, "X")
    assert gadgets.shortfall(res) == "out-of-sample not positive; score 10 vs champion 8"
    assert gadgets.shortfall(_duel(True)(None, "X")) == ""


def test_fox_lab_tune_and_test(sandbox, monkeypatch):
    monkeypatch.setenv("DREADFOX_WORKSHOP_SOURCE", "fox")
    rec = workshop.lab_tune("ABC", by="fox")
    assert rec["style"] == "fox_classic" and rec["recipe"]["entry"][0]["block"] == "any"
    t = workshop.lab_test("ABC", {"entry": [{"block": "fox_dip", "dip_pct": 7}], "exit": {"time_stop_bars": 10}})
    assert t["rules"].startswith("[1d] IN: fox_dip") and t["id"].startswith("L-")
    out = workshop.do_evolve("ABC", ["rsi", "ma"], "1d")           # the Fox breeds in the lab: no quota
    assert out.startswith("L-")


def test_fox_classic_is_the_default_champion():
    r = backtest.fox_classic()
    assert gadgets.champion("ZZZZ")["gid"] == "classic"
    kinds = [c["block"] for c in r["entry"][0]["of"]]
    assert kinds == ["fox_dip", "fox_breakout", "fox_pullback", "fox_reversal"]
    assert r["exit"]["patience"]["k_strong"] == 3.0 and r["exit"]["protect_uptrend"]


def test_fox_dip_matches_the_live_entry_signal():
    from dreadfox import signals, game
    rnd = random.Random(9)
    closes, x = [], 100.0
    for _ in range(200):
        x *= 1 + rnd.uniform(-0.03, 0.03)
        closes.append(x)
    b = bars_from(closes)
    S = recipes.Series(b)
    s = game.cfg()["strategy"]
    for i in range(30, 200):
        live = signals.entry_signal(b[:i], b[i]["close"], s)["signal"]
        assert live == S.check({"block": "fox_dip", "dip_pct": s["dip_pct_below_20d_high"]}, i), i


def test_lab_does_not_use_the_owls_quota(sandbox):
    workshop.CURRENT.write_text(json.dumps({"day": "2030-01-02", "tickers": ["ABC"]}))
    rec = workshop.lab_evolve("ABC", ["ma", "rsi"], "1d", [], "uptrend_swing")
    assert rec["recipe"] and workshop.delivered("2030-01-02") == set()
    assert workshop.lab_runs()[0]["id"] == rec["id"]
    msg = workshop.lab_hand_in(rec["id"], "Tidewarden's Lantern", "spell", "buys the dips of a rising tide")
    assert "is a challenger on ABC" in msg
    assert next(iter(gadgets.load()["assign"].values()))["stage"] == "candidate"
    ev = workshop.events()
    assert {e["by"] for e in ev} == {"user"} and ev[-1]["cmd"] == "forge"


# ---------------- the Fox's settings ----------------

def test_fox_sets_unlocked_settings_and_can_revert(tmp_path, monkeypatch):
    from dreadfox import game, settings
    import shutil
    cfgf = tmp_path / "config.json"
    shutil.copy(game.CONFIG, cfgf)
    monkeypatch.setattr(game, "CONFIG", cfgf)
    monkeypatch.setattr(game, "STATE", tmp_path)
    monkeypatch.setattr(game, "sync", lambda: {})
    monkeypatch.setattr(settings, "CHANGES", tmp_path / "changes.jsonl")
    import dreadfox.chat as chat
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    with pytest.raises(ValueError):
        settings.set_direct("exposure.max_total_invested_pct", "500", "more!")      # locked: the user's
    with pytest.raises(ValueError):
        settings.set_direct("gadgets.live.trade_hours", "regular", "calmer")       # locked too
    with pytest.raises(ValueError):
        settings.set_direct("pair_trading.conviction_mult", "[0.1, 9]", "bolder")   # the user's 4x range
    assert not settings.is_locked("gadgets.live.pct_of_hp")                    # item sizing is the Fox's (2026-12-09)
    old = settings.get("strategy.dip_pct_below_20d_high")
    rec = settings.set_direct("strategy.dip_pct_below_20d_high", "6", "deeper dips worked better")
    assert rec["status"] == "changed" and settings.get("strategy.dip_pct_below_20d_high") == 6.0
    settings.revert(rec["id"])
    assert settings.get("strategy.dip_pct_below_20d_high") == old


# ---------------- the gadget watcher ----------------

class FakeBroker:
    def __init__(self):
        self.orders = []

    def buy_market(self, sym, qty, reason=""):
        self.orders.append(("buy", sym, qty))
        return {"id": "o1"}

    def exit_market(self, sym, qty, reason=""):
        self.orders.append(("sell", sym, qty))
        return {"id": "o2"}

    def order_status(self, oid):
        return {"state": "filled", "average_price": 100.0}


def test_gadget_watcher_buys_and_takes_target(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: None)
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
                            "exit": {"target_pct": 2}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "ABC")] = {"gid": g, "symbol": "ABC", "stage": "deployed"}
    gadgets.save(d)
    days = bars_from([100.0] * 100, start="2024-01-01")
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": days})
    monkeypatch.setattr(gadget_exec.game, "sync", lambda: {"sheet": {"hp": 10000}})
    import dreadfox.raid as raid
    monkeypatch.setattr(raid, "record_open", lambda *a, **k: "R-1")
    import dreadfox.wards as wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    b = FakeBroker()
    now = datetime(2024, 6, 3, 14, 35, tzinfo=timezone.utc)        # a Monday, 10:35 ET
    gadget_exec.tick(b, {}, {"ABC": {"price": 100.0}}, log=lambda m: None, now=now)
    assert b.orders == [("buy", "ABC", 5)]                         # 5% of 10,000 HP at $100
    gadget_exec.tick(b, {"ABC": {"qty": 5}}, {"ABC": {"price": 101.0}}, log=lambda m: None, now=now)
    assert len(b.orders) == 1                                      # below the +2% target: hold
    gadget_exec.tick(b, {"ABC": {"qty": 5}}, {"ABC": {"price": 102.5}}, log=lambda m: None, now=now)
    assert b.orders[-1] == ("sell", "ABC", 5)
    (tmp_path / "KILL").write_text("")
    gadget_exec.tick(b, {}, {"ABC": {"price": 100.0}}, log=lambda m: None, now=now + timedelta(days=1))
    assert len(b.orders) == 2                                      # kill switch: nothing


def _one_item(sandbox, tmp_path, monkeypatch, recorded):
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: None)
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
                            "exit": {"target_pct": 2}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "ABC")] = {"gid": g, "symbol": "ABC", "stage": "deployed"}
    gadgets.save(d)
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": bars_from([100.0] * 100, start="2024-01-01")})
    monkeypatch.setattr(gadget_exec.game, "sync", lambda: {"sheet": {"hp": 10000}})
    import dreadfox.raid as raid
    monkeypatch.setattr(raid, "record_open", lambda sym, qty, *a, **k: recorded.append(qty) or "R-1")
    import dreadfox.wards as wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    return datetime(2024, 6, 3, 14, 35, tzinfo=timezone.utc)


def test_item_buy_is_cut_to_what_this_tickers_margin_requirement_allows(sandbox, tmp_path, monkeypatch):
    recorded = []
    now = _one_item(sandbox, tmp_path, monkeypatch, recorded)
    b = FakeBroker()
    seen = {}
    b.margin_buy_qty = lambda sym, px, reserve_pct=0.0: (seen.update(r=reserve_pct) or 3,
                                                         "maintenance excess carries 3 share(s) at ABC's 90%")
    logs = []
    gadget_exec.tick(b, {}, {"ABC": {"price": 100.0}}, log=logs.append, now=now)
    assert b.orders == [("buy", "ABC", 3)] and recorded == [3]                 # 5 wanted, 3 fit
    assert any("buy cut to 3" in m and "90%" in m for m in logs)


def test_a_refused_buy_retries_at_robinhoods_limit_and_never_records_a_phantom(sandbox, tmp_path, monkeypatch):
    import rh_individual.broker as rb
    recorded = []
    now = _one_item(sandbox, tmp_path, monkeypatch, recorded)
    b = FakeBroker()

    def buy(sym, qty, reason=""):
        b.orders.append(("buy", sym, qty))
        if qty > 2:
            raise rb.OrderRejected("refused", rb.max_qty_from_refusal(
                "You can only purchase 2 shares of ABC with your available maintenance excess."))
        return {"id": "o1"}
    b.buy_market = buy
    gadget_exec.tick(b, {}, {"ABC": {"price": 100.0}}, log=lambda m: None, now=now)
    assert b.orders == [("buy", "ABC", 5), ("buy", "ABC", 2)] and recorded == [2]

    recorded.clear()
    b2 = FakeBroker()
    b2.order_status = lambda oid: {"state": "rejected", "cumulative_quantity": "0"}
    (tmp_path / "exec.json").unlink()
    gadget_exec.tick(b2, {}, {"ABC": {"price": 100.0}}, log=lambda m: None, now=now)
    assert b2.orders == [("buy", "ABC", 5)] and recorded == []                 # rejected after sending: no trade


def test_a_buy_that_did_not_go_through_is_tried_each_minute_while_the_bar_signal_stands(sandbox, tmp_path,
                                                                                          monkeypatch):
    recorded = []
    now = _one_item(sandbox, tmp_path, monkeypatch, recorded)
    b = FakeBroker()
    room = {"n": 0}
    b.margin_buy_qty = lambda sym, px, reserve_pct=0.0: (room["n"], f"margin carries {room['n']} share(s)")
    logs = []
    gadget_exec.tick(b, {}, {"ABC": {"price": 100.0}}, log=logs.append, now=now)           # bar close: no room
    gadget_exec.tick(b, {}, {"ABC": {"price": 100.0}}, log=logs.append, now=now + timedelta(minutes=1))
    assert b.orders == [] and sum("no whole share fits" in m for m in logs) == 1           # said once, not each minute
    room["n"] = 2                                                                          # margin freed up
    gadget_exec.tick(b, {}, {"ABC": {"price": 100.0}}, log=logs.append, now=now + timedelta(minutes=2))
    assert b.orders == [("buy", "ABC", 2)] and recorded == [2]
    gadget_exec.tick(b, {"ABC": {"qty": 2}}, {"ABC": {"price": 100.0}}, log=logs.append, now=now + timedelta(minutes=3))
    assert len(b.orders) == 1                                                              # bought: waits for its sell


# ---------------- the uptrend-swing style and the lab ----------------

def _is_trend(c):
    return c["block"] in ("compare", "trend") and (
        c.get("left", c.get("ind", {})).get("ind") in ("close", "sma", "ema", "plus_di", "supertrend", "ichimoku_tenkan",
                                                       "macd", "aroon_osc", "wma")
        or c["block"] == "trend")


def test_uptrend_swing_keeps_its_roles():
    rnd = random.Random(5)
    seed = evolve.Seed(["ma", "supertrend", "rsi", "bollinger"], "1h", ["1d"], "uptrend_swing")
    r = seed.random(rnd)
    for _ in range(300):                                    # many generations of mutation + crossover
        r = evolve.mutate(evolve.crossover(r, seed.random(rnd), rnd, seed), seed, rnd)
        v = recipes.validate(r)
        assert len(v["entry"]) >= 2                         # the filter plus at least one dip trigger
        assert v["entry"][0].get("tf") == "1d"              # the trend filter reads the coarser timeframe
        assert v["exit"]["exit_on"], "the spike exit must survive"
        for c in v["entry"][1:]:                            # dip triggers are oversold tests, never trend tests
            if c["block"] == "compare" and isinstance(c["right"], (int, float)):
                assert c["op"] == "<" or c["left"]["ind"] in ("roc",)


def test_handing_in_makes_a_challenger_never_a_paper_trial(sandbox, monkeypatch):
    monkeypatch.setattr(workshop, "BLUEPRINTS", workshop.DIR.parent / "bp.json")
    workshop.CURRENT.write_text(json.dumps({"day": "2030-01-02", "tickers": ["ABC"]}))
    monkeypatch.setenv("DREADFOX_WORKSHOP_SOURCE", "owl")
    workshop.do_evolve("ABC", ["rsi", "ma"], "1d")
    workshop.submit("ABC", "Warp Axe of Chaos", "rides the rebounds")
    assert gadgets.load()["assign"] == {}                         # the owl's line-up waits for the Fox
    monkeypatch.setenv("DREADFOX_WORKSHOP_SOURCE", "fox")
    out = workshop.forge("B-2030-01-02-ABC", "ABC", by="fox", why="best risk/reward in the line-up")
    a = next(iter(gadgets.load()["assign"].values()))
    assert a["stage"] == "candidate" and "paper" not in a and "challenger on ABC" in out
    assert not gadgets.deployed()                                  # nothing trades until it is crowned


# ---------------- manual triggers ----------------

def test_manual_rehunt_gives_fresh_blueprints_and_keeps_used_ones(sandbox, tmp_path, monkeypatch):
    from dreadfox import warden_study as ws, bars as archive
    from datetime import timedelta
    monkeypatch.setattr(workshop, "BLUEPRINTS", tmp_path / "bp.json")
    monkeypatch.setattr(ws, "DIR", tmp_path / "w")
    monkeypatch.setattr(ws, "STATUS", tmp_path / "w" / "status.json")
    monkeypatch.setattr(ws, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(ws, "market_clock", lambda now=None: {"open_now": True, "next_day": "2030-01-02",
                                                              "next_open": datetime.now(timezone.utc) - timedelta(hours=1)})
    monkeypatch.setattr(archive, "collect", lambda syms=None, tfs=None, mark=True: {})
    monkeypatch.setattr(archive, "DIR", tmp_path / "bars")
    import dreadfox.chat as chat
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    assert ws.hunt(tickers=["ABC"], use_model=False) == {"skipped": "market open"}
    r = ws.hunt(force=True, tickers=["ABC"], use_model=False, forge=False)   # manual: works while open
    assert r["done"] == 1 and workshop.blueprints("ABC")[0]["id"] == "B-2030-01-02-ABC"
    monkeypatch.setenv("DREADFOX_WORKSHOP_SOURCE", "fox")
    workshop.forge("B-2030-01-02-ABC", "ABC", by="fox", why="good")           # the Fox used it
    r = ws.hunt(force=True, tickers=["ABC"], use_model=False, forge=False, redo=True)
    ids = [b["id"] for b in workshop.blueprints("ABC")]
    assert r["done"] == 1 and ids == ["B-2030-01-02-ABC", "B-2030-01-02-ABC-2"]
    assert workshop.blueprints("ABC")[0]["status"] == "forged"                # the used one is kept


def test_a_new_ticker_without_history_is_deferred_not_hunted_every_hour(sandbox, tmp_path, monkeypatch):
    from dreadfox import warden_study as ws, bars as archive
    from datetime import timedelta
    monkeypatch.setattr(workshop, "BLUEPRINTS", tmp_path / "bp.json")
    monkeypatch.setattr(ws, "DIR", tmp_path / "w")
    monkeypatch.setattr(ws, "STATUS", tmp_path / "w" / "status.json")
    monkeypatch.setattr(ws, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(ws, "market_clock", lambda now=None: {"open_now": False, "next_day": "2030-01-02",
                                                              "next_open": None})
    monkeypatch.setattr(archive, "collect", lambda syms=None, tfs=None, mark=True: {})
    monkeypatch.setattr(archive, "DIR", tmp_path / "bars")
    import dreadfox.chat as chat
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    real = backtest.data_for
    monkeypatch.setattr(backtest, "data_for", lambda sym, tfs=None: {} if sym == "NEWB" else real(sym, tfs))
    tried = []
    real_auto = ws.auto_hunt
    monkeypatch.setattr(ws, "auto_hunt", lambda day, sym, log: tried.append(sym) or real_auto(day, sym, log))
    r = ws.hunt(tickers=["ABC", "NEWB"], use_model=False, forge=False)
    assert r["done"] == 1 and tried == ["ABC"]                          # NEWB: no usable history, deferred
    r = ws.hunt(tickers=["ABC", "NEWB"], use_model=False, forge=False)  # the next hourly run
    assert r == {"skipped": "quota met for 2030-01-02", "deferred": ["NEWB"]} and tried == ["ABC"]


def test_forge_now_launches_once(tmp_path, monkeypatch):
    from dreadfox import warden_study as ws
    monkeypatch.setattr(ws, "FORGE_STATUS", tmp_path / "forge.json")
    monkeypatch.setattr(workshop, "EVENTS", tmp_path / "e.jsonl")
    calls = []
    monkeypatch.setattr(ws.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    assert ws.launch_forge("by hand") is True
    assert calls and calls[0][0] == "systemd-run" and calls[0][-2:] == [str(ws.ROOT / "dreadfox" / "run_fox.sh"), "forge"]
    assert ws.forge_running() and ws.launch_forge("again") is False            # never two at once


def test_the_fox_sees_his_gadgets_at_work(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec.game, "read_journal", lambda: [])
    assert "No enchanted items are deployed" in gadget_exec.status_md()
    g = gadgets.add_recipe({**R, "title": "Warp Axe of Chaos", "kind": "item"})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "SQQQ")] = {"gid": g, "symbol": "SQQQ", "stage": "deployed"}
    gadgets.save(d)
    (tmp_path / "exec.json").write_text(json.dumps({gadgets.key(g, "SQQQ"): {
        "trade": {"trade_id": "R-1", "qty": 7, "entry": 45.5, "peak": 46, "bars": 3}, "pending_exit": None}}))
    assert gadget_exec.shares_by_symbol() == {"SQQQ": 7}
    md = gadget_exec.status_md()
    assert "Deployed:** Warp Axe of Chaos" in md and "7 SQQQ bought at 45.50" in md



def test_enchanted_item_kinds_follow_the_asset_type():
    c = {"assets": {"MU": {"item_type": "stock"}, "GD": {"item_type": "dividend_stock"},
                    "TQQQ": {"item_type": "leveraged", "leveraged": True}, "SQQQ": {"item_type": "hedge", "inverse": True,
                                                                                    "leveraged": True},
                    "SCHD": {"item_type": "income_etf"}, "TLT": {"item_type": "bond_etf"}}}
    assert {s: kinds.kind_for(s, c) for s in c["assets"]} == {
        "MU": "item", "GD": "charm", "TQQQ": "spell", "SQQQ": "hex", "SCHD": "chalice", "TLT": "ward"}
    assert set(kinds.NOT_TRADED_YET) <= set(kinds.KINDS)
    assert "enchanted kind: Hex" in kinds.identity("SQQQ", c)


# ---------------- skills across tickers ----------------

def test_cross_check_and_using_a_skill_only_where_it_fits(sandbox, monkeypatch):
    monkeypatch.setattr(workshop, "universe_symbols", lambda: ["AAA", "BBB", "CCC"])
    g = gadgets.add_recipe({**R, "title": "Warp Axe of Chaos"})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "AAA")] = {"gid": g, "symbol": "AAA", "stage": "live"}      # saved on AAA
    gadgets.save(d)
    fits_on = {"BBB"}
    def fake_duel(r, sym, data=None, st=None, champ_cache=None):
        ok = sym in fits_on
        return {"beats": ok, "margin": 9 if ok else -3,
                "challenger": {"full": {"score": 20, "trades": 9, "total_return_pct": 12, "max_drawdown_pct": 3},
                               "out_of_sample": {"score": 5, "trades": 2}},
                "champion": {"full": {"score": 11}, "out_of_sample": {"score": 1}}}
    monkeypatch.setattr(gadgets, "duel", fake_duel)
    fits = workshop.cross_check(gadgets.load()["recipes"][g]["recipe"], "AAA")
    assert [f["symbol"] for f in fits] == ["BBB"]                # never the origin, only where it beats the champion
    assert g in gadgets.proven()
    gadgets.refresh_fits()
    assert [f["symbol"] for f in gadgets.load()["recipes"][g]["fits"]] == ["BBB"]
    with pytest.raises(ValueError, match="does not fit CCC"):
        gadgets.use_item(g, "CCC", "try")
    a = gadgets.use_item(g, "BBB", "same use case")
    assert a["stage"] == "deployed" and gadgets.champion("BBB")["gid"] == g
    from dreadfox import acquired
    assert acquired.governing("BBB", gadgets.load(), []) == "Warp Axe of Chaos (deployed)"
    assert acquired.governing("CCC", gadgets.load(), []) == "Fox Classic rules"


def test_the_rule_crowns_the_best_and_keeps_former_champions(sandbox, monkeypatch):
    monkeypatch.setattr(workshop, "BLUEPRINTS", workshop.DIR.parent / "bp.json")
    g1 = gadgets.add_recipe({**R, "title": "First Lantern", "kind": "item"})
    g2 = gadgets.add_recipe({**R, "title": "Second Lantern", "kind": "item", "exit": {"time_stop_bars": 7}})
    scores = {g1: 20.0, g2: 30.0}
    by_title = {"First Lantern": g1, "Second Lantern": g2}

    def duel(r, sym, data=None, st=None, champ_cache=None):
        me = scores[by_title[r["title"]]]
        ch = gadgets.champion(sym)
        champ = scores.get(ch["gid"], 8.0)
        return {**_duel(me >= champ + 5, score=me, champ=champ)(None, sym), "margin": me - champ}
    monkeypatch.setattr(gadgets, "duel", duel)
    for g in (g1, g2):
        gadgets.add_candidate(g, "ABC", duel(gadgets.load()["recipes"][g]["recipe"], "ABC"), "test")
    res = workshop.crown_qualifying(by="fox")
    assert [x["src"] for x in res] == [g2]                               # the best qualifying one wins
    assert gadgets.champion("ABC")["gid"] == g2 and [a["gid"] for a in gadgets.deployed()] == [g2]
    scores[g1] = 40.0                                                    # a later backtest: g1 is better now
    res = workshop.crown_qualifying(by="fox")
    assert [x["src"] for x in res] == [g1] and gadgets.champion("ABC")["gid"] == g1
    old = gadgets.load()["assign"][gadgets.key(g2, "ABC")]
    assert old["stage"] == "live" and old["former_champion"]["replaced_by"] == g1    # kept, not retired
    assert [a["gid"] for a in gadgets.formers()] == [g2]
    scores[g2] = 50.0                                                    # and the former champion wins it back
    res = workshop.crown_qualifying(by="fox")
    assert [x["src"] for x in res] == [g2] and gadgets.champion("ABC")["gid"] == g2
    assert "former_champion" not in gadgets.load()["assign"][gadgets.key(g2, "ABC")]
    assert [a["gid"] for a in gadgets.deployed()] == [g2]
    assert workshop.crown_qualifying(by="fox") == []                    # nothing beats the champion now


def test_a_later_hunt_with_new_strategies_starts_another_forge(tmp_path, monkeypatch):
    from dreadfox import warden_study as ws
    import dreadfox.chat as chat
    monkeypatch.setattr(workshop, "DIR", tmp_path / "hunts")
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    bps = [{"day": "2030-01-02", "id": f"B-{i}"} for i in range(3)]
    monkeypatch.setattr(workshop, "blueprints", lambda sym=None: bps)
    monkeypatch.setattr(ws, "FORGE_STATUS", tmp_path / "forge.json")
    monkeypatch.setattr(ws.brain, "forge_waits_for_claude", lambda: False)
    started = []
    monkeypatch.setattr(ws, "launch_forge", lambda why, log=None: started.append(why) or True)
    assert ws.start_forge("2030-01-02", print) and "complete" in started[-1]
    assert not ws.start_forge("2030-01-02", print)                      # nothing new: no second forge
    bps.append({"day": "2030-01-02", "id": "B-new"})                    # e.g. a ticker added later that night
    assert ws.start_forge("2030-01-02", print) and "added 1 new strategy" in started[-1]
    assert len(started) == 2


def _forge_sandbox(tmp_path, monkeypatch):
    from dreadfox import warden_study as ws
    import dreadfox.chat as chat
    monkeypatch.setattr(workshop, "DIR", tmp_path / "hunts")
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    monkeypatch.setattr(workshop, "blueprints", lambda sym=None: [{"day": "2030-01-02", "id": "B-0"}])
    monkeypatch.setattr(ws, "FORGE_STATUS", tmp_path / "forge.json")
    started = []
    monkeypatch.setattr(ws, "launch_forge", lambda why, log=None: started.append(why) or True)
    return ws, started


def test_a_failed_forge_is_started_again_by_the_next_hourly_run_a_few_times_at_most(tmp_path, monkeypatch):
    ws, started = _forge_sandbox(tmp_path, monkeypatch)
    monkeypatch.setattr(ws.brain, "forge_waits_for_claude", lambda: False)
    assert ws.start_forge("2030-01-02", print)
    for _ in range(5):                                                  # each forge times out (exit 124)
        ws.FORGE_STATUS.write_text(json.dumps({"state": "failed", "exit": 124}))
        ws.start_forge("2030-01-02", print)
    assert len(started) == ws.FORGE_TRIES and "trying again" in started[-1]
    ws.FORGE_STATUS.write_text(json.dumps({"state": "done", "exit": 0}))
    assert not ws.start_forge("2030-01-02", print)


def test_the_forge_waits_for_claude_instead_of_running_on_the_local_backup(tmp_path, monkeypatch):
    ws, started = _forge_sandbox(tmp_path, monkeypatch)
    down = {"v": True}
    monkeypatch.setattr(ws.brain, "forge_waits_for_claude", lambda: down["v"])
    assert not ws.start_forge("2030-01-02", print) and started == []    # Claude at its usage limit: wait
    down["v"] = False                                                   # an hour later Claude answers again
    assert ws.start_forge("2030-01-02", print) and "complete" in started[-1]


def test_a_deep_open_loss_cannot_be_crowned_and_a_champion_with_one_steps_down(sandbox, monkeypatch):
    monkeypatch.setattr(gadgets, "evidence_bar", lambda tf=None: (5.0, 10, 3))
    monkeypatch.setattr(gadgets, "open_loss_limit", lambda: 10.0)
    res = {"challenger": {"full": {"score": 90, "trades": 33, "open": {"unrealized_pct": -40.2}},
                          "out_of_sample": {"score": 30, "trades": 6}},
           "champion": {"full": {"score": 20}, "out_of_sample": {"score": 5}}}
    assert "a trade still open at -40.2%" in gadgets.shortfall(res)
    g = gadgets.add_recipe({**R, "title": "Greatblade", "kind": "item"})
    gadgets.add_candidate(g, "ABC", {**res, "beats": True}, "test")
    monkeypatch.setattr(gadgets, "duel", lambda r, s, data=None, st=None, champ_cache=None: {**res, "beats": True})
    gadgets.crown_challenger(g, "ABC", "old rules")
    assert gadgets.champion("ABC")["gid"] == g
    monkeypatch.setattr(backtest, "evaluate", lambda r, data, st, **k: {"full": {"open": {"unrealized_pct": -40.2}}})
    out = gadgets.recheck_champions()
    assert out and out[0]["gid"] == g and gadgets.champion("ABC")["gid"] == "classic"
    a = gadgets.load()["assign"][gadgets.key(g, "ABC")]
    assert a["stage"] == "live" and a["former_champion"]["replaced_by"] == "classic" and not gadgets.deployed()


def test_an_open_loss_counts_in_full_in_the_score(monkeypatch):
    monkeypatch.setattr(backtest, "_STUCK_W", 1.0)
    assert backtest.score({"total_return_pct": 50, "max_drawdown_pct": 10, "open": {"unrealized_pct": -40}}) == 5.0


def test_takeover_recalls_the_item_and_hands_its_open_trade_to_the_fox(sandbox, tmp_path, monkeypatch):
    journal = sandbox
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    import dreadfox.chat as chat
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    g = gadgets.add_recipe({**R, "title": "Kratos Lance", "kind": "item"})
    res = {"challenger": {"full": {"score": 20, "trades": 12}, "out_of_sample": {"score": 3, "trades": 4}},
           "champion": {"full": {"score": 8}, "out_of_sample": {"score": 1}}, "beats": True}
    gadgets.add_candidate(g, "KTOS", res, "test")
    monkeypatch.setattr(gadgets, "duel", lambda *a, **k: res)
    gadgets.crown_challenger(g, "KTOS", "test")
    (tmp_path / "exec.json").write_text(json.dumps({gadgets.key(g, "KTOS"): {"trade": {"qty": 6, "entry": 31.0}}}))
    assert [t["symbol"] for t in gadget_exec.open_trades()] == ["KTOS"]
    with pytest.raises(ValueError, match="open trade"):                     # the Fox alone may not (an open
        gadget_exec.takeover(g, "KTOS", "manage KTOS yourself", by="fox")    # item trade ends by its own rules)
    msg = gadget_exec.takeover(g, "KTOS", "the user: manage KTOS yourself", by="user")
    assert "recalled" in msg and "6 shares" in msg
    assert not gadgets.deployed() and gadget_exec.open_trades() == []          # the watcher no longer manages it
    assert any(e == "gadget_released" and k["qty"] == 6 for e, k in journal)
    assert gadget_exec.release(g, "KTOS") is None                             # nothing left to release


def test_the_user_can_crown_below_the_bar_and_the_pin_holds(sandbox, monkeypatch):
    monkeypatch.setattr(workshop, "BLUEPRINTS", workshop.DIR.parent / "bp.json")
    strong = gadgets.add_recipe({**R, "title": "Strong Blade", "kind": "item"})
    weak = gadgets.add_recipe({**R, "title": "Guarded Blade", "kind": "item", "exit": {"time_stop_bars": 7}})
    scores = {strong: 50.0, weak: 20.0}
    by_title = {"Strong Blade": strong, "Guarded Blade": weak}

    def duel(r, sym, data=None, st=None, champ_cache=None):
        me = scores[by_title[r["title"]]]
        champ = scores.get(gadgets.champion(sym)["gid"], 8.0)
        return {**_duel(me >= champ + 5, score=me, champ=champ)(None, sym), "margin": me - champ}
    monkeypatch.setattr(gadgets, "duel", duel)
    workshop.crown(strong, "ABC", "the rule", by="fox")
    with pytest.raises(ValueError, match="does not qualify"):                    # the normal crown still refuses
        workshop.crown(weak, "ABC", "mine", by="user")
    with pytest.raises(ValueError, match="only the user"):                       # the Fox can't force it
        gadgets.crown_challenger(weak, "ABC", "x", by="fox", force=True)
    asked = []
    msg = workshop.crown_user(weak, "ABC", "my choice", confirm=lambda q: asked.append(q) or True)
    assert asked and "PINNED" in asked[0] and "now ABC's champion" in msg
    assert gadgets.champion("ABC")["gid"] == weak and gadgets.pinned("ABC")["why"] == "my choice"
    assert [a["gid"] for a in gadgets.deployed()] == [weak]
    gadgets.add_candidate(strong, "ABC", duel(gadgets.load()["recipes"][strong]["recipe"], "ABC"), "former")
    assert workshop.crown_qualifying(by="fox") == []                              # the forge leaves it alone
    assert gadgets.champion("ABC")["gid"] == weak
    for fn in (gadgets.recall, gadgets.retire):                                   # the Fox may not undo it
        with pytest.raises(ValueError, match="pinned"):
            fn(weak, "ABC", "no", by="fox")
    with pytest.raises(ValueError, match="pinned"):
        gadgets.crown_challenger(strong, "ABC", "beats it", by="fox")
    workshop.crown(strong, "ABC", "back to the strong one", by="user")            # the user can change it any time
    assert gadgets.champion("ABC")["gid"] == strong and gadgets.pinned("ABC")
    gadgets.recall(strong, "ABC", "user recall", by="user")                       # and recall their own pick


def test_the_fox_crafts_the_users_idea_into_a_reusable_item(sandbox, tmp_path, monkeypatch):
    # 2026-12-01: in chat the Fox could only read blueprints; now he turns the user's description into an item
    from dreadfox import workshop as ws
    monkeypatch.setattr(ws, "EVENTS", tmp_path / "events.jsonl")
    monkeypatch.setattr(ws, "cross_check", lambda r, origin, syms=None, cache=None:
                        [{"symbol": "XYZ", "score": 40.0, "champion_score": 10.0, "margin": 30.0}])
    out = ws.craft("Dip Fang", ws.EXAMPLE_RECIPE, "bites the oversold dips", "ABC", by="fox")
    g = out.split("(")[1].split(")")[0]
    d = gadgets.load()
    assert d["recipes"][g]["crafted"]["by"] == "fox" and d["recipes"][g]["recipe"]["title"] == "Dip Fang"
    assert "ABC: score" in out and "XYZ (40.0 vs 10.0)" in out
    assert d["assign"][gadgets.key(g, "ABC")]["stage"] == "candidate"          # tested, not crowned by itself
    assert g in gadgets.crafted() and g not in gadgets.proven()               # reusable before any crowning ...
    monkeypatch.setattr(gadgets, "duel", lambda r, sym, **k: {"beats": False, "challenger": {"full": {"score": 1}},
                                                               "champion": {"full": {"score": 9}}})
    with pytest.raises(ValueError, match="does not fit"):                    # ... but only where the evidence holds
        gadgets.use_item(g, "QQQ", "user asked")


def test_blocks_shows_every_indicator_and_a_valid_example():
    from dreadfox import workshop as ws
    text = ws.blocks()
    assert "rsi" in text and "supertrend" in text and "trail_pct" in text and "workshop craft" in text
    recipes.validate(ws.EXAMPLE_RECIPE)


# ---------------- Enchanted Items page: ON/off switches (2026-12-01) ----------------

def _crowned(g, sym, stage="live"):
    d = gadgets.load()
    d["assign"][gadgets.key(g, sym)] = {"gid": g, "symbol": sym, "stage": stage, "since": "2026-12-01T00:00:00+00:00",
                                        "backtest": {"full": {"score": 30, "trades": 12}, "oos": {"score": 4},
                                                     "baseline_score": 10}}
    gadgets.save(d)


def test_one_item_on_per_ticker_and_replace_switches_the_other_off(sandbox):
    a = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    b = gadgets.add_recipe({**R, "title": "Blade B", "kind": "item", "exit": {"time_stop_bars": 9}})
    _crowned(a, "ABC", "deployed")
    _crowned(b, "ABC")
    with pytest.raises(ValueError, match="already ON for ABC"):
        gadgets.deploy(b, "ABC", "try", by="fox")
    assert gadgets.on_ticker("ABC")["gid"] == a
    gadgets.deploy(b, "ABC", "better now", by="fox", replace=True)
    assert [x["gid"] for x in gadgets.deployed()] == [b]
    assert gadgets.load()["assign"][gadgets.key(a, "ABC")]["stage"] == "live"
    gadgets.deploy(b, "ABC", "again", by="fox")                                  # switching ON what is ON is fine


def test_an_item_the_user_switches_off_stays_off_for_the_fox(sandbox):
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    _crowned(g, "ABC", "deployed")
    gadgets.recall(g, "ABC", "not now", by="user")
    assert gadgets.load()["assign"][gadgets.key(g, "ABC")]["user_off"]["why"] == "not now"
    with pytest.raises(ValueError, match="switched OFF by the user"):
        gadgets.deploy(g, "ABC", "I like it", by="fox")
    with pytest.raises(ValueError, match="switched OFF by the user"):
        gadgets.crown_challenger(g, "ABC", "the rule", by="fox")
    gadgets.deploy(g, "ABC", "back on", by="user")                              # the user switches it back on
    a = gadgets.load()["assign"][gadgets.key(g, "ABC")]
    assert a["stage"] == "deployed" and "user_off" not in a
    gadgets.recall(g, "ABC", "fox recall", by="fox")                            # the Fox's own OFF does not lock it
    gadgets.deploy(g, "ABC", "fox on", by="fox")


def test_catalog_lists_crowned_items_with_a_switch_per_ticker(sandbox):
    a = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    b = gadgets.add_recipe({**R, "title": "Blade B", "kind": "item", "exit": {"time_stop_bars": 9}})
    c = gadgets.add_recipe({**R, "title": "Waiting C", "kind": "item", "exit": {"time_stop_bars": 11}})
    _crowned(a, "ABC", "deployed")
    _crowned(a, "XYZ")
    _crowned(b, "QQQ")
    _crowned(c, "ABC", "candidate")                                             # a challenger: not in the list
    gadgets.crown("ABC", a)
    rows = gadgets.catalog(open_trades=[{"gid": a, "symbol": "ABC", "qty": 3, "entry": 10.0, "opened": "x"}])
    assert [r["title"] for r in rows] == ["Axe A", "Blade B"]                   # ON items first
    ax = rows[0]
    assert ax["on"] == 1 and [(t["symbol"], t["on"], t["champion"]) for t in ax["tickers"]] == \
        [("ABC", True, True), ("XYZ", False, False)]
    assert ax["tickers"][0]["open_trade"]["qty"] == 3
    assert rows[1]["on"] == 0



def test_an_items_overall_switch_turns_every_ticker_on_or_off(sandbox):
    a = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    b = gadgets.add_recipe({**R, "title": "Blade B", "kind": "item", "exit": {"time_stop_bars": 9}})
    for sym in ("ABC", "XYZ", "QQQ"):
        _crowned(a, sym)
    _crowned(b, "QQQ", "deployed")                                             # another item already ON for QQQ
    r = gadgets.switch_item(a, True, "all on", by="user")
    assert r["changed"] == ["ABC", "XYZ"] and r["conflicts"] == [{"symbol": "QQQ", "gid": b, "title": "Blade B"}]
    r = gadgets.switch_item(a, True, "all on", by="user", replace=True)
    assert r["changed"] == ["QQQ"] and gadgets.on_ticker("QQQ")["gid"] == a
    r = gadgets.switch_item(a, False, "all off", by="user")
    assert sorted(r["changed"]) == ["ABC", "QQQ", "XYZ"] and not gadgets.deployed()
    assert all(x["user_off"] for x in gadgets.load()["assign"].values() if x["gid"] == a)


def test_retest_scores_each_item_against_what_would_trade_the_ticker_otherwise(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(gadgets, "RETEST", tmp_path / "retest.json")
    a = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    b = gadgets.add_recipe({**R, "title": "Blade B", "kind": "item", "exit": {"time_stop_bars": 9}})
    _crowned(a, "ABC", "deployed")
    _crowned(b, "ABC")                                                          # OFF: compared with Axe A
    _crowned(b, "XYZ", "deployed")                                              # ON: compared with Fox Classic
    out = gadgets.retest_all(force=True)
    rows = out["rows"]
    assert rows[gadgets.key(b, "ABC")]["vs"] == a and rows[gadgets.key(b, "ABC")]["vs_title"] == "Axe A"
    assert rows[gadgets.key(b, "XYZ")]["vs"] == "classic" and rows[gadgets.key(a, "ABC")]["vs"] == "classic"
    r = rows[gadgets.key(b, "XYZ")]
    assert r["edge"] == round(r["score"] - r["vs_score"], 2) and r["beats"] == (not r["missing"])
    assert gadgets.retest_all()["ts"] == out["ts"]                              # cached until it is 30 minutes old
    cat = {(it["gid"], t["symbol"]): t for it in gadgets.catalog() for t in it["tickers"]}
    assert cat[(b, "XYZ")]["now"]["edge"] == r["edge"]
    assert "edge" in gadgets.retest_line(r)


def test_each_item_knows_its_origin_and_opens_its_report_on_its_home_ticker(sandbox):
    g = gadgets.add_recipe({**R, "title": "Axe A", "kind": "item"})
    d = gadgets.load()
    d["recipes"][g].update(blueprint="B-2026-11-30-NVDA", forged_by="fox")
    gadgets.save(d)
    _crowned(g, "PLTR", "deployed")
    _crowned(g, "NVDA")
    it = next(i for i in gadgets.catalog() if i["gid"] == g)
    assert it["origin"]["symbol"] == "NVDA" and it["origin"]["day"] == "2026-11-30"
    assert "owl's NVDA hunt of 2026-11-30" in it["origin"]["text"]
    assert it["home"] == "NVDA"                                                # where it was bred, not the first ON one


def test_gadget_watcher_scales_in_on_fresh_signals_and_sells_every_layer(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    closed = []
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: closed.append([x["trade_id"] for x in tr["layers"]]))
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": "<", "right": 100}],
                            "exit": {"target_pct": 3, "max_layers": 3}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "ABC")] = {"gid": g, "symbol": "ABC", "stage": "deployed"}
    gadgets.save(d)
    days = {"v": None}
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": days["v"]})
    monkeypatch.setattr(gadget_exec.game, "sync", lambda: {"sheet": {"hp": 60000}})
    import dreadfox.raid as raid
    ids = iter(["R-1", "R-2", "R-3"])
    monkeypatch.setattr(raid, "record_open", lambda *a, **k: next(ids))
    import dreadfox.wards as wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    b = FakeBroker()
    now = datetime(2024, 6, 3, 14, 35, tzinfo=timezone.utc)
    held = {}

    def day(n, last, price):
        days["v"] = bars_from([100.0] * 99 + [last], start="2024-01-01")
        gadget_exec.tick(b, held, {"ABC": {"price": price}}, log=lambda m: None, now=now + timedelta(days=n))
        held["ABC"] = {"qty": sum(q if s == "buy" else -q for s, _, q in b.orders)}

    day(0, 99.0, 99.0)
    assert b.orders == [("buy", "ABC", 10)]                        # 5% of 60,000 HP, a third of it, at $99
    day(1, 99.5, 99.5)
    assert len(b.orders) == 1                                      # still the same signal: no add
    day(2, 100.5, 100.5)                                           # the signal switches off
    day(3, 98.0, 98.0)                                             # a fresh signal: second layer
    assert b.orders[-1] == ("buy", "ABC", 10)
    tr = gadget_exec._load()[gadgets.key(g, "ABC")]["trade"]
    assert tr["qty"] == 20 and len(tr["layers"]) == 2 and tr["peak"] == 100.5   # the trail keeps the peak seen before the dip buy
    day(4, 101.0, tr["entry"] * 1.031)                             # +3% on the average cost
    assert b.orders[-1] == ("sell", "ABC", 20) and closed == [["R-1", "R-2"]]


class SessionBroker(FakeBroker):
    """A broker that also trades outside regular hours (limit orders) and knows the overnight market."""
    def __init__(self, all_day=False, px=100.0):
        super().__init__()
        self.all_day, self.px = all_day, px

    def session_order(self, side, sym, qty, reason=""):
        self.orders.append(("limit-" + side, sym, qty))
        return {"filled": qty, "avg_price": self.px, "order_id": "L1"}

    def price(self, sym):
        return self.px

    def all_day_tradable(self, sym):
        return self.all_day

    def overnight_cfg(self):
        return {"size_pct": 50}


def test_items_trade_after_hours_with_limits_and_overnight_only_where_the_ticker_has_it(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: None)
    monkeypatch.setattr(gadgets, "cfg", lambda: {"pct_of_hp": 5.0, "max_open": 3, "trade_hours": "24h"})
    g = gadgets.add_recipe({"tf": "30m", "entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 0}],
                            "exit": {"target_pct": 2}, "hours": "24h"})          # proven trading outside regular hours
    d = gadgets.load()
    d["assign"][gadgets.key(g, "ABC")] = {"gid": g, "symbol": "ABC", "stage": "deployed"}
    gadgets.save(d)
    t0 = datetime(2024, 6, 1, 0, 0, tzinfo=timezone.utc)
    rows = [{"date": (t0 + timedelta(minutes=30 * k)).isoformat().replace("+00:00", "Z"), "open": 100.0, "high": 100.5,
             "low": 99.5, "close": 100.0, "volume": 1000.0} for k in range(200)]
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"30m": rows})
    monkeypatch.setattr(gadget_exec.game, "sync", lambda: {"sheet": {"hp": 10000}})
    import dreadfox.raid as raid
    monkeypatch.setattr(raid, "record_open", lambda *a, **k: "R-1")
    import dreadfox.wards as wards
    monkeypatch.setattr(wards, "blocking", lambda: None)
    b = SessionBroker(all_day=False)
    after = datetime(2024, 6, 3, 21, 30, tzinfo=timezone.utc)        # Monday 17:30 ET: after-hours
    gadget_exec.tick(b, {}, {}, log=lambda m: None, now=after)
    assert b.orders == [("limit-buy", "ABC", 5)]                    # a limit order, not a market order
    night = datetime(2024, 6, 4, 2, 0, tzinfo=timezone.utc)          # Monday 22:00 ET: the overnight market
    b.px = 103.0
    gadget_exec.tick(b, {"ABC": {"qty": 5}}, {}, log=lambda m: None, now=night)
    assert len(b.orders) == 1                                       # ABC has no overnight market: it waits
    b.all_day = True
    gadget_exec.tick(b, {"ABC": {"qty": 5}}, {}, log=lambda m: None, now=night)
    assert b.orders[-1] == ("limit-sell", "ABC", 5)                 # target hit overnight: sold there
    monkeypatch.setattr(gadgets, "cfg", lambda: {"pct_of_hp": 5.0, "max_open": 3, "trade_hours": "regular"})
    gadget_exec.tick(b, {}, {}, log=lambda m: None, now=after + timedelta(days=1))
    assert len(b.orders) == 2                                       # regular-only setting: nothing after hours


def test_short_charts_need_fewer_trades(monkeypatch):
    """A good 5m or 10m strategy may make only 5 or 7 trades in its weeks of history: the bar asks for fewer there."""
    study = {"min_trades": 10, "min_oos_trades": 3, "beat_by": 5.0,
             "min_trades_by_tf": {"5m": 5, "10m": 5, "30m": 7}, "min_oos_trades_by_tf": {"5m": 2, "10m": 2}}
    monkeypatch.setattr(game, "cfg", lambda: {"warden": {"study": study}})
    assert gadgets.evidence_bar() == (5.0, 10, 3) and gadgets.evidence_bar("1d") == (5.0, 10, 3)
    assert gadgets.evidence_bar("5m") == (5.0, 5, 2) and gadgets.evidence_bar("24h:10m") == (5.0, 5, 2)
    assert gadgets.evidence_bar("30m") == (5.0, 7, 3) and gadgets.evidence_bar("1h") == (5.0, 10, 3)
    res = _duel(False, trades=6, oos_trades=2, score=20, oos=3, champ=8)(None, "X")
    assert gadgets.shortfall(res) == "6/10 trades; 2/3 out-of-sample trades"          # daily: not enough
    assert gadgets.shortfall({**res, "tf": "5m"}) == ""                                 # a 5m duel: it qualifies
    assert gadgets.shortfall(res, "10m") == ""
    assert gadgets.bar_by_tf() == {"5m": [5, 2], "10m": [5, 2], "30m": [7, 3]}

    ch = {"full": {"trades": 6, "score": 20, "from": "2030-01-01"}, "out_of_sample": {"trades": 2, "score": 3}}
    champ = {"full": {"score": 8}, "out_of_sample": {"score": 1}}
    monkeypatch.setattr(gadgets.backtest, "evaluate", lambda r, *a, **k: champ if k.get("since") else ch)
    monkeypatch.setattr(gadgets, "champion_recipe", lambda s: {})
    assert gadgets.duel({"tf": "5m"}, "X", data={}, st={})["beats"]
    assert not gadgets.duel({"tf": "1d"}, "X", data={}, st={})["beats"]


def test_an_item_takes_in_the_users_shares_and_sells_them_with_its_own(sandbox, tmp_path, monkeypatch):
    """SQQQ, 2026-12-09: the item held 3 shares at 44.855, the user bought 27 at 45.71 (adopted). Its exit at 45.94
    must sell all 30 (above the average cost + the Oath's lock), not just its own 3."""
    from dreadfox import raid
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    told, closed = [], []
    monkeypatch.setattr(gadget_exec, "_tell", told.append)
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: closed.append([x["trade_id"] for x in tr["layers"]]))
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 1e9}],
                            "exit": {"target_pct": 2.4}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "SQQQ")] = {"gid": g, "symbol": "SQQQ", "stage": "deployed"}
    gadgets.save(d)
    (tmp_path / "exec.json").write_text(json.dumps({gadgets.key(g, "SQQQ"): {"trade": {
        "trade_id": "R-1", "qty": 3, "entry": 44.855, "peak": 44.855, "bars": 1, "opened": "2026-12-09T15:00:00Z",
        "layers": [{"trade_id": "R-1", "qty": 3, "entry": 44.855, "bar": 0}]}}}))
    raids = [{"trade_id": "R-1", "symbol": "SQQQ", "qty": 3, "entry": 44.855, "rationale": f"gadget:{g} x"},
             {"trade_id": "R-2", "symbol": "SQQQ", "qty": 27, "entry": 45.71, "rationale": raid.ADOPTED + " (27 sh)"},
             {"trade_id": "R-3", "symbol": "NVDA", "qty": 4, "entry": 150.0, "rationale": raid.ADOPTED},
             {"trade_id": "R-4", "symbol": "SQQQ", "qty": 0.5, "entry": 45.0, "rationale": raid.ADOPTED}]
    monkeypatch.setattr(raid, "open_raids", lambda: raids)
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": bars_from([45.0] * 100)})
    b = FakeBroker()
    now = datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)
    held = {"SQQQ": {"qty": 30.5}}
    gadget_exec.tick(b, held, {"SQQQ": {"price": 45.5}}, log=lambda m: None, now=now)
    tr = gadget_exec._load()[gadgets.key(g, "SQQQ")]["trade"]
    assert b.orders == [] and tr["qty"] == 30 and [x["trade_id"] for x in tr["layers"]] == ["R-1", "R-2"]
    assert abs(tr["entry"] - (3 * 44.855 + 27 * 45.71) / 30) < 1e-9 and "27 SQQQ you bought" in told[0]
    gadget_exec.tick(b, held, {"SQQQ": {"price": 45.5}}, log=lambda m: None, now=now)
    assert gadget_exec._load()[gadgets.key(g, "SQQQ")]["trade"]["qty"] == 30      # taken in once
    gadget_exec.tick(b, held, {"SQQQ": {"price": 45.94}}, log=lambda m: None, now=now)   # +2.4% on ITS 44.855
    assert b.orders == [("sell", "SQQQ", 30)] and closed == [["R-1", "R-2"]]   # its target, as if alone: all 30


def test_the_users_shares_follow_the_items_exit_signal_above_the_oath_floor(sandbox, tmp_path, monkeypatch):
    """The item's exit signal sells the user's shares with its own, once the price clears the average cost +
    the Oath's lock (the broker's Oath judges the whole position)."""
    from dreadfox import raid
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: None)
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 1e9}],
                            "exit": {"target_pct": 10}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "SQQQ")] = {"gid": g, "symbol": "SQQQ", "stage": "deployed"}
    gadgets.save(d)
    (tmp_path / "exec.json").write_text(json.dumps({gadgets.key(g, "SQQQ"): {"pending_exit": "exit signal", "trade": {
        "trade_id": "R-1", "qty": 3, "entry": 44.855, "peak": 44.855, "bars": 1, "opened": "2026-12-09T15:00:00Z",
        "layers": [{"trade_id": "R-1", "qty": 3, "entry": 44.855, "bar": 0}]}}}))
    monkeypatch.setattr(raid, "open_raids", lambda: [
        {"trade_id": "R-2", "symbol": "SQQQ", "qty": 27, "entry": 45.71, "rationale": raid.ADOPTED}])
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": bars_from([45.0] * 100)})
    b = FakeBroker()
    now = datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)
    held = {"SQQQ": {"qty": 30}}
    gadget_exec.tick(b, held, {"SQQQ": {"price": 45.80}}, log=lambda m: None, now=now)   # under 45.62 x 1.005
    assert b.orders == []
    gadget_exec.tick(b, held, {"SQQQ": {"price": 45.975}}, log=lambda m: None, now=now)
    assert b.orders == [("sell", "SQQQ", 30)]


def test_an_item_with_no_trade_open_trades_the_users_shares(sandbox, tmp_path, monkeypatch):
    """Shares the user buys are the items' to trade, not just the Fox's: an item that is on starts a trade from them
    (no buy) and its sell rules sell them; an item that is off leaves them to the Fox."""
    from dreadfox import raid
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    closed = []
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    monkeypatch.setattr(gadget_exec, "_close", lambda tr, px, why: closed.append([x["trade_id"] for x in tr["layers"]]))
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 1e9}],
                            "exit": {"target_pct": 2}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "SQQQ")] = {"gid": g, "symbol": "SQQQ", "stage": "off"}
    gadgets.save(d)
    monkeypatch.setattr(raid, "open_raids", lambda: [
        {"trade_id": "R-9", "symbol": "SQQQ", "qty": 27, "entry": 45.71, "rationale": raid.ADOPTED}])
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": bars_from([45.0] * 100)})
    b = FakeBroker()
    now = datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)
    held = {"SQQQ": {"qty": 27}}
    gadget_exec.tick(b, held, {"SQQQ": {"price": 46.0}}, log=lambda m: None, now=now)
    assert not gadget_exec._load().get(gadgets.key(g, "SQQQ"), {}).get("trade")   # off: the Fox keeps them
    d = gadgets.load()
    d["assign"][gadgets.key(g, "SQQQ")]["stage"] = "deployed"
    gadgets.save(d)
    gadget_exec.tick(b, held, {"SQQQ": {"price": 46.0}}, log=lambda m: None, now=now)
    tr = gadget_exec._load()[gadgets.key(g, "SQQQ")]["trade"]
    assert b.orders == [] and tr["qty"] == 27 and tr["entry"] == 45.71 and tr["trade_id"] == "R-9"
    gadget_exec.tick(b, held, {"SQQQ": {"price": 46.65}}, log=lambda m: None, now=now)   # +2.06% on 45.71
    assert b.orders == [("sell", "SQQQ", 27)] and closed == [["R-9"]]


def test_shares_released_to_the_fox_are_not_taken_back(sandbox, tmp_path, monkeypatch):
    from dreadfox import raid
    monkeypatch.setattr(gadget_exec, "STATE_F", tmp_path / "exec.json")
    monkeypatch.setattr(gadget_exec, "KILL", tmp_path / "KILL")
    monkeypatch.setattr(gadget_exec, "_tell", lambda m: None)
    g = gadgets.add_recipe({"entry": [{"block": "compare", "left": {"ind": "close"}, "op": ">", "right": 1e9}],
                            "exit": {"target_pct": 2}})
    d = gadgets.load()
    d["assign"][gadgets.key(g, "SQQQ")] = {"gid": g, "symbol": "SQQQ", "stage": "deployed"}
    gadgets.save(d)
    monkeypatch.setattr(raid, "open_raids", lambda: [
        {"trade_id": "R-9", "symbol": "SQQQ", "qty": 27, "entry": 45.71, "rationale": raid.ADOPTED}])
    monkeypatch.setattr(gadget_exec, "_data", lambda rec, sym, ts, cache: {"1d": bars_from([45.0] * 100)})
    now = datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)
    tick = lambda: gadget_exec.tick(FakeBroker(), {"SQQQ": {"qty": 27}}, {"SQQQ": {"price": 46.0}},
                                    log=lambda m: None, now=now)
    tick()
    assert gadget_exec._load()[gadgets.key(g, "SQQQ")]["trade"]["qty"] == 27
    assert gadget_exec.release(g, "SQQQ", "keep them", by="user")["qty"] == 27
    tick()
    assert not gadget_exec._load()[gadgets.key(g, "SQQQ")].get("trade")         # stays the Fox's


def test_any_ticker_is_fetched_on_demand_once(tmp_path, monkeypatch):
    from dreadfox import backtest, bars as B
    monkeypatch.setattr(B, "AUTO_FETCH", True)
    monkeypatch.setattr(B, "DIR", tmp_path)
    monkeypatch.setattr(B, "EXT_DIR", tmp_path / "ext")
    monkeypatch.setattr(B, "_tried", {})
    monkeypatch.setattr(B, "_headers", lambda: {})
    calls = []

    def fake_fetch(symbols, tf, headers=None, bounds="regular"):
        calls.append((tuple(symbols), tf, bounds))
        ts = "2026-12-09" if tf == "1d" else "2026-12-09T15:00:00Z"
        return {"UVIX": [[ts, 1, 2, 0.5, 1.5, 100]]}
    monkeypatch.setattr(B, "fetch", fake_fetch)
    data = backtest.data_for("UVIX")                               # never collected: fetched now
    assert data["1d"][0]["close"] == 1.5 and {c[1] for c in calls} == set(B.ORDER)
    assert not (tmp_path / "last_collect.json").exists()          # a partial fetch doesn't mark the nightly collect
    n = len(calls)
    backtest.data_for("UVIX")
    assert len(calls) == n                                         # already archived: no refetch
    monkeypatch.setattr(B, "fetch", lambda *a, **k: {})
    assert B.ensure("NOPE") is False and B.ensure("NOPE") is False   # unknown symbol: one try an hour
