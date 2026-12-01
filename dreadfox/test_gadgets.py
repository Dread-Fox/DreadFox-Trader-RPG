"""Gadgets: recipes, indicators, honest multi-timeframe backtests, evolution, the workshop, the pipeline
(candidate -> paper -> live -> deployed) and the gadget watcher."""
import json
import random
from datetime import date, datetime, timedelta, timezone

import pytest

from dreadfox import backtest, evolve, gadget_exec, gadgets, indicators, kinds, recipes, ta, workshop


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
    assert r["entry"][0]["left"]["period"] == 30 and r["exit"]["target_pct"] == 100 and r["exit"]["time_stop_bars"] == 7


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
    monkeypatch.setattr(gadgets, "LIB", tmp_path / "g.json")
    monkeypatch.setattr(gadgets, "CHAMPS", tmp_path / "champs.json")
    monkeypatch.setattr(gadgets, "NOTES", tmp_path / "notes.json")
    journal = []
    monkeypatch.setattr(gadgets.game, "append", lambda ev, **k: journal.append((ev, k)))
    monkeypatch.setattr(backtest, "settings", lambda: {"oath": True, "min_lock_pct": 0.5, "cost_bps": 0})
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
    monkeypatch.setattr(gadgets, "evidence_bar", lambda: (5.0, 10, 3))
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
        settings.set_direct("gadgets.live.pct_of_hp", "50", "bigger")              # locked too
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
    monkeypatch.setattr(archive, "collect", lambda syms=None, tfs=None: {})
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
    monkeypatch.setattr(archive, "collect", lambda syms=None, tfs=None: {})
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
    assert g in gadgets.skills()
    gadgets.refresh_skill_fits()
    assert [f["symbol"] for f in gadgets.load()["recipes"][g]["fits"]] == ["BBB"]
    with pytest.raises(ValueError, match="does not fit CCC"):
        gadgets.use_skill(g, "CCC", "try")
    a = gadgets.use_skill(g, "BBB", "same use case")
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
    monkeypatch.setattr(gadgets, "evidence_bar", lambda: (5.0, 10, 3))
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
    msg = gadget_exec.takeover(g, "KTOS", "the user: manage KTOS yourself", by="fox")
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
