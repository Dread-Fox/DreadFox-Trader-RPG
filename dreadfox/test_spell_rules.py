"""Spells of any kind from the user's description (the user's rule, 2026-12-10): guards with conditions and action
spells the watcher runs by itself, every order through the broker, applied only on the user's Yes."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from dreadfox import chat, command, game, recipes, spell_rules as sr, spells

NOW = datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)          # Wednesday 11:00 ET: regular hours


@pytest.fixture
def box(tmp_path, monkeypatch):
    cfg = {"iron_purse": {"enabled": True}, "assets": {"NVDA": {"sectors": ["Technology"]},
                                                       "GDX": {"sectors": ["Gold & Silver Miners"]}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    monkeypatch.setattr(game, "CONFIG", tmp_path / "config.json")
    monkeypatch.setattr(game, "STATE", tmp_path)
    monkeypatch.setattr(sr, "STATE_F", tmp_path / "spell_rules.json")
    monkeypatch.setattr(game, "append", lambda *a, **k: None)
    monkeypatch.setattr(game, "sync", lambda: {})
    monkeypatch.setattr(command, "tell", lambda t: None)
    said = []
    monkeypatch.setattr(chat, "append", lambda role, text, note=False: said.append(text))
    hist = [{"ts": datetime.now(timezone.utc).isoformat(), "role": "user",
             "text": "make a spell that sells half of anything that drops 8% from my cost"}]
    monkeypatch.setattr(chat, "history", lambda n=None: hist)
    (tmp_path / "account.json").write_text(json.dumps({"cash": 5000, "positions": [
        {"symbol": "NVDA", "qty": 10, "price": 100.0}, {"symbol": "GDX", "qty": 50, "price": 100.0}]}))
    return tmp_path, said


class FakeBroker:
    def __init__(self, scope="fox_only", fox=None, locked=None, refuse=None):
        self.calls, self.scope, self.fox, self.locked, self.refuse = [], scope, fox or {}, locked or {}, refuse

    def limits(self):
        return {"sell_scope": self.scope, "allowlist": ["NVDA", "GDX", "AMD"]}

    def fox_holdings(self):
        return self.fox

    def item_locked(self):
        return self.locked

    def _do(self, *a):
        if self.refuse:
            raise RuntimeError(self.refuse)
        self.calls.append(a)
        return {}

    def exit_market(self, sym, qty, why):
        return self._do("sell", sym, qty)

    def session_order(self, side, sym, qty, why):
        self._do("session_" + side, sym, qty)
        return {"filled": qty}

    def buy_market(self, sym, qty, why):
        return self._do("buy", sym, qty)

    def switch_to_trailing(self, sym, qty, pct, why):
        return self._do("trail", sym, qty, pct)

    def open_trailing_orders(self, sym):
        return []

    def open_stop_orders(self, sym):
        return [{"stop_price": "80"}] if sym == "NVDA" else []

    def raise_stop(self, sym, stop, why):
        return self._do("raise_stop", sym, stop)

    def place_stop(self, sym, qty, stop, why):
        return self._do("stop", sym, qty, stop)

    def auto_trail(self, sym):
        return 4.0


POS = {"NVDA": {"qty": 10, "avg_cost": 120.0}, "GDX": {"qty": 50, "avg_cost": 80.0}}
QUOTES = {"NVDA": {"price": 100.0, "prev_close": 104.0}, "GDX": {"price": 100.0, "prev_close": 99.0}}
CUT = {"name": "Cut the losers", "kind": "action", "when": [{"block": "position", "field": "gain_pct", "op": "<=",
                                                             "value": -8}],
       "then": {"do": "sell", "pct": 50}, "why": "the user's rule"}


def _cast(p):
    return spells.fox_create(p, "sells half of anything that drops 8% from my cost")


def test_actions_and_guards_validate_and_read_plainly():
    r = sr.validate(CUT)
    assert r["kind"] == "action" and r["targets"] == "holdings" and r["repeat"] == "daily" and r["hours"] == "regular"
    d = sr.describe(r)
    assert "sell 50%" in d and "gain since the average cost (%) <= -8" in d and "Oath" in d
    old = sr.validate({"name": "TQQQ Cap", "tickers": ["tqqq"], "max_position_dollars": 3000})   # the old format
    assert old["kind"] == "guard" and old["tickers"] == ["TQQQ"] and "past $3,000" in sr.describe(old)
    piv = sr.validate({"name": "Pivot trim", "kind": "action", "tf": "1h",
                       "when": [{"block": "pivot_rejection", "level": 2},
                                {"block": "live_price", "op": ">", "ind": {"ind": "pivot_r1"}},
                                {"block": "time", "from": "10:00", "to": "15:30", "days": ["Monday", "fri"]}],
                       "then": {"do": "trail", "trail_pct": "auto"}, "repeat": "cooldown", "cooldown_min": 90})
    assert piv["when"][0]["period"] == 1 and piv["when"][2]["days"] == ["mon", "fri"]
    assert "pivot" in sr.describe(piv) and "ATR width" in sr.describe(piv) and "90 minutes" in sr.describe(piv)
    for bad in ({**CUT, "when": []},                                        # an action needs a condition
                {**CUT, "then": {"do": "launch"}},
                {**CUT, "then": {"do": "sell", "pct": 500}},
                {**CUT, "targets": "watchlist"},                            # selling needs holdings
                {**CUT, "then": {"do": "buy"}},                             # no amount
                {**CUT, "when": [{"block": "position", "field": "vibes", "op": "<", "value": 1}]},
                {**CUT, "when": [{"block": "rsi_below", "level": 30, "colour": "red"}]},
                {**CUT, "when": [{"block": "time", "days": ["someday"]}]},
                {**CUT, "tf": "2h"},
                {"name": "No effect", "kind": "guard"}):
        with pytest.raises(ValueError):
            sr.validate(bad)


def test_facts_and_time_conditions():
    ctx = sr.Ctx(now=NOW, quotes=QUOTES, positions=POS,
                 account={"equity": 20000, "cash": 5000, "invested": 15000, "day_start": 21000})
    H = lambda when, sym="NVDA": sr.holds(sr.validate({**CUT, "when": when}), sym, ctx)
    assert H([{"block": "position", "field": "gain_pct", "op": "<", "value": -15}])            # -16.7%
    assert not H([{"block": "position", "field": "gain_pct", "op": "<", "value": -15}], "GDX")  # +25%
    assert H([{"block": "position", "field": "day_change_pct", "op": "<", "value": -3}])        # -3.8%
    assert H([{"block": "position", "field": "weight_pct", "op": ">", "value": 4}])             # 5%
    assert H([{"block": "account", "field": "day_change_pct", "op": "<", "value": -4}])         # -4.8%
    assert not H([{"block": "account", "field": "cash_pct", "op": ">", "value": 30}])           # 25%
    assert H([{"block": "time", "from": "10:30", "to": "11:30", "days": ["wed"]}])
    assert not H([{"block": "time", "days": ["thu"]}])


def _bars(n=60, step=1.0):
    return [{"date": (datetime(2026, 9, 1) + timedelta(days=k)).date().isoformat(), "open": 100 + k * step,
             "high": 101 + k * step, "low": 99 + k * step, "close": 100 + k * step, "volume": 1e6} for k in range(n)]


def test_strategy_conditions_read_completed_bars(monkeypatch):
    ctx = sr.Ctx(now=NOW, quotes={"NVDA": {"price": 300.0}}, positions=POS)
    monkeypatch.setattr(ctx, "data", lambda sym, tfs: {"1d": _bars()})
    up = sr.validate({**CUT, "when": [{"block": "price_above_ema", "period": 20}]})
    down = sr.validate({**CUT, "when": [{"block": "price_below_ema", "period": 20}]})
    assert sr.holds(up, "NVDA", ctx) and not sr.holds(down, "NVDA", ctx)
    live = sr.validate({**CUT, "when": [{"block": "live_price", "op": ">", "ind": {"ind": "ema", "period": 20}}]})
    assert sr.holds(live, "NVDA", ctx)
    ctx.quotes["NVDA"]["price"] = 10.0
    assert not sr.holds(live, "NVDA", ctx)
    monkeypatch.setattr(ctx, "data", lambda sym, tfs: {"1d": _bars(10)})
    assert not sr.holds(up, "NVDA", ctx)                       # too little history: never acts


def test_the_watcher_runs_action_spells_through_the_broker(box):
    tmp, said = box
    sid = _cast(CUT)["id"]
    assert next(r for r in spells.listing() if r["id"] == sid)["kind"] == "custom_action"
    bk = FakeBroker(scope="any")
    assert sr.tick(bk, POS, QUOTES, log=lambda m: None, now=NOW) == []
    assert bk.calls == [("sell", "NVDA", 5)]                    # half of 10; GDX is in gain
    assert any("Cut the losers" in t and "sold 5 NVDA" in t for t in said)
    sr.tick(bk, POS, QUOTES, log=lambda m: None, now=NOW + timedelta(hours=1))
    assert len(bk.calls) == 1                                   # once a day
    sr.tick(bk, POS, QUOTES, log=lambda m: None, now=NOW + timedelta(days=1))
    assert len(bk.calls) == 2                                   # the next day again
    spells.fox_switch(sid, False, "sells half of anything that drops 8% from my cost")
    sr.tick(bk, POS, QUOTES, log=lambda m: None, now=NOW + timedelta(days=2))
    assert len(bk.calls) == 2                                   # switched off: nothing


def test_only_shares_the_fox_may_sell_and_refusals_wait(box):
    _cast(CUT)
    bk = FakeBroker(fox={"NVDA": 6}, locked={"NVDA": 2})        # fox_only: 6 of his, 2 of them in an item trade
    sr.tick(bk, POS, QUOTES, log=lambda m: None, now=NOW)
    assert bk.calls == [("sell", "NVDA", 2)]                    # half of the 4 sellable
    _, = [k for k in game.cfg()["custom_spells"]]
    bad = FakeBroker(scope="any", refuse="Oath of the Iron Purse: below cost")
    sr.STATE_F.unlink()
    sr.tick(bad, POS, QUOTES, log=lambda m: None, now=NOW)
    st = json.loads(sr.STATE_F.read_text())
    mem = next(iter(st.values()))["tickers"]["NVDA"]
    assert "retry_after" in mem and "last" not in mem          # refused: not counted, tried again later
    bad.refuse = None
    sr.tick(bad, POS, QUOTES, log=lambda m: None, now=NOW + timedelta(minutes=5))
    assert bad.calls == []                                      # not before RETRY_MIN
    sr.tick(bad, POS, QUOTES, log=lambda m: None, now=NOW + timedelta(minutes=sr.RETRY_MIN + 1))
    assert bad.calls == [("sell", "NVDA", 5)]


def test_buy_trail_stop_alert_and_limits(box):
    _cast({"name": "Buy the dip", "kind": "action", "targets": "watchlist", "tickers": ["AMD", "GDX"],
           "when": [{"block": "time", "days": ["wed"]}], "then": {"do": "buy", "dollars": 1000}, "max_per_day": 1})
    _cast({"name": "Trail winners", "kind": "action",
           "when": [{"block": "position", "field": "gain_pct", "op": ">", "value": 20}],
           "then": {"do": "trail", "trail_pct": "auto"}, "repeat": "position"})
    _cast({"name": "Tighten NVDA", "kind": "action", "tickers": ["NVDA"],
           "when": [{"block": "position", "field": "shares", "op": ">", "value": 0}],
           "then": {"do": "stop", "below_pct": 5}})
    _cast({"name": "Ping me", "kind": "action", "sectors": ["Gold & Silver Miners"],
           "when": [{"block": "position", "field": "day_change_pct", "op": ">", "value": 0.5}],
           "then": {"do": "alert", "wake": True}})
    quotes = {**QUOTES, "AMD": {"price": 50.0}}
    bk = FakeBroker(scope="any")
    wake = sr.tick(bk, POS, quotes, log=lambda m: None, now=NOW)
    assert ("buy", "AMD", 20) in bk.calls and not any(c[:2] == ("buy", "GDX") for c in bk.calls)   # 1 a day
    assert ("trail", "GDX", 50, 4.0) in bk.calls                # +25%: the ATR trail
    assert ("raise_stop", "NVDA", 95.0) in bk.calls             # 80 -> 95, only ever up
    assert [w["symbol"] for w in wake] == ["GDX"] and wake[0]["kind"] == "spell"
    n = len(bk.calls)
    sr.tick(bk, POS, quotes, log=lambda m: None, now=NOW + timedelta(hours=2))
    assert not any(c[0] == "trail" for c in bk.calls[n:])       # "position": once per holding...
    sr.tick(bk, {"NVDA": POS["NVDA"]}, quotes, log=lambda m: None, now=NOW + timedelta(days=1))   # Thu: GDX sold
    sr.tick(bk, POS, quotes, log=lambda m: None, now=NOW + timedelta(days=2))                     # Fri: bought back
    assert sum(c[0] == "trail" for c in bk.calls) == 2          # ...again after it was sold and bought back


def test_extended_hours_only_when_the_spell_says_so(box):
    _cast(CUT)
    after = datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)  # 17:00 ET: after-hours
    bk = FakeBroker(scope="any")
    sr.tick(bk, POS, QUOTES, log=lambda m: None, now=after)
    assert bk.calls == []
    cs = game.cfg()["custom_spells"]
    sid = next(iter(cs))
    spells.fox_create({**CUT, "hours": "extended"}, "sells half of anything that drops 8% from my cost", sid=sid)
    sr.tick(bk, POS, QUOTES, log=lambda m: None, now=after)
    assert bk.calls == [("session_sell", "NVDA", 5)]           # a limit order walked from the midpoint


def test_guards_with_conditions_block_only_while_they_hold(box):
    _cast({"name": "No Friday buys", "kind": "guard", "side": "buy", "refuse": True,
           "when": [{"block": "time", "days": ["fri"]}]})
    _cast({"name": "Small adds only", "kind": "guard", "side": "buy", "max_position_dollars": 1500,
           "when": [{"block": "position", "field": "shares", "op": ">", "value": 0}]})
    fri = datetime(2026, 12, 11, 16, 0, tzinfo=timezone.utc)
    assert "No Friday buys" in spells.custom_block("AMD", "buy", 1, 50.0, held_qty=0, now=fri)
    assert spells.custom_block("AMD", "buy", 1, 50.0, held_qty=0, now=NOW) is None
    assert "over its cap" in spells.custom_block("NVDA", "buy", 10, 100.0, held_qty=10, now=NOW)
    assert spells.custom_block("AMD", "buy", 100, 100.0, held_qty=0, now=NOW) is None   # nothing held: no cap


def test_the_users_yes_casts_an_action_spell(box, monkeypatch):
    from dreadfox import confirmations as cf
    tmp, said = box
    monkeypatch.setattr(cf, "F", tmp / "confirm.json")
    it = cf.prepare("spell_create", {"p": CUT}, "sells half of anything that drops 8% from my cost")
    assert "action spell" in it["title"] and "watcher" in it["detail"]
    assert not game.cfg().get("custom_spells")                  # nothing before the Yes
    cf.answer(it["id"], True)
    (r,) = game.cfg()["custom_spells"].values()
    assert r["kind"] == "action" and r["then"] == {"do": "sell", "pct": 50.0}
    with pytest.raises(ValueError):
        cf.prepare("spell_create", {"p": CUT}, "sell everything right now please")   # not the user's words


def test_preview_says_what_it_would_do(box, monkeypatch):
    _, said = box

    class B(FakeBroker):
        def login(self):
            pass

        def positions(self):
            return {"NVDA": 10, "GDX": 50}

        def avg_cost(self, s):
            return POS[s]["avg_cost"]

        def price(self, s):
            return 100.0
    out = sr.preview(CUT, B())
    assert "Cut the losers" in out and "NVDA: HOLDS now" in out and "GDX: not now" in out
