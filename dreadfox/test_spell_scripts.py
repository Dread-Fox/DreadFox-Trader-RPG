"""Script spells (the user's rule, 2026-12-10): the Fox writes Python tools that use outside APIs, sandboxed, pinned
to the exact code the user said Yes to; they read the account live, publish shared facts and trade as approved, every order through the broker."""
import json
import shutil
from datetime import date, datetime, timezone

import pytest

from dreadfox import dividends, facts, game, spell_rules as sr, spell_scripts as ss, spells
from dreadfox.test_spell_rules import POS, QUOTES, FakeBroker, box  # noqa: F401  (the fixture)

NOW = datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)          # Wednesday 11:00 ET: regular hours
NIGHT = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)
WORDS = "find the next ex-dividend dates online"
BWRAP = pytest.mark.skipif(not shutil.which("bwrap"), reason="bubblewrap not installed")

CODE = '''
def run(ctx):
    print("looking at", len(ctx["holdings"]), "holdings")
    out = {"facts": {}, "orders": [], "notes": []}
    for sym, h in ctx["holdings"].items():
        out["facts"]["dividend:" + sym] = {"ex_date": "2026-12-11", "declared": True, "amount": 0.5, "source": "test"}
        if h["price"] and h["avg_cost"] and h["price"] < h["avg_cost"] * 0.9:
            out["orders"].append({"do": "sell", "symbol": sym, "pct": 50, "why": "down 10%"})
    out["notes"].append("key ends " + ctx["secrets"].get("TEST_KEY", "none")[-2:])
    return out
'''
SPELL = {"name": "Ex-date scout", "kind": "script", "code": CODE, "every_min": 60, "hours": "always",
         "publishes": ["dividend:"], "secrets": ["TEST_KEY"], "may_order": True, "why": "the user's request"}


@pytest.fixture
def sbox(box, monkeypatch):  # noqa: F811
    tmp, said = box
    monkeypatch.setattr(ss, "DIR", tmp / "spell_scripts")
    monkeypatch.setattr(ss, "STATE_F", tmp / "spell_scripts.json")
    monkeypatch.setattr(ss, "SECRETS_F", tmp / "spell_secrets.json")
    monkeypatch.setattr(facts, "F", tmp / "facts.json")
    (tmp / "spell_secrets.json").write_text(json.dumps({"TEST_KEY": "sk-secret-42"}))
    from dreadfox import chat
    monkeypatch.setattr(chat, "history", lambda n=None: [{"ts": datetime.now(timezone.utc).isoformat(),
                                                          "role": "user", "text": WORDS}])
    return tmp, said


def test_validation_and_plain_words():
    r = ss.validate_script(SPELL)
    assert r["max_orders_per_day"] == 3 and r["timeout_s"] == 60 and r["order_hours"] == "regular" and r["publishes"] == ["dividend:"]
    d = ss.describe(r)
    assert "TEST_KEY" in d and "dividend:" in d
    assert "def run(ctx)" in ss.card_detail(r)                     # the card shows the whole code
    for bad in ({**SPELL, "code": "x = 1"},                         # no run()
                {**SPELL, "code": "def run(ctx):\n  return {"},     # does not parse
                {**SPELL, "domains": ["http://evil.com/x"]},
                {**SPELL, "secrets": ["lower"]},
                {**SPELL, "max_orders_per_day": 99}):
        with pytest.raises(ValueError):
            ss.validate_script(bad)


def test_the_saved_code_is_pinned(sbox):
    sid = spells.fox_create(SPELL, WORDS)["id"]
    r = game.cfg()["custom_spells"][sid]
    assert r["kind"] == "script" and "code" not in r and r["sha256"] == ss.sha(CODE)
    assert ss.code_of(sid, r) == CODE
    (ss.DIR / f"{sid}.py").write_text(CODE + "\n# changed\n")
    with pytest.raises(Exception):
        ss.code_of(sid, r)


def test_results_stay_inside_what_the_user_approved():
    r = ss.validate_script(SPELL)
    out = ss.check_result({"facts": {"dividend:JEPI": {"ex_date": "2026-12-22"}},
                           "orders": [{"do": "sell", "symbol": "nvda", "pct": 50},
                                      {"do": "launch", "symbol": "NVDA"}, {"do": "alert", "symbol": "NVDA"}]}, r)
    assert out["orders"][0]["symbol"] == "NVDA" and len(out["rejected"]) == 2
    with pytest.raises(ValueError):
        ss.check_result({"facts": {"news:NVDA": "x"}}, r)             # outside its prefixes
    none = ss.check_result({"orders": [{"do": "sell", "symbol": "NVDA", "pct": 50}]}, {**r, "may_order": False})
    assert not none["orders"] and none["rejected"]


@BWRAP
def test_the_sandbox_hides_home_and_blocks_other_hosts(sbox):
    code = '''
import os, socket
def run(ctx):
    seen = {"home": os.path.exists(os.path.expanduser("~kaito")) or os.path.exists("/home/kaito"),
            "env": sorted(k for k in os.environ if k.startswith("RH") or "TOKEN" in k)}
    try:
        socket.getaddrinfo("example.org", 443)
        seen["net"] = "reached"
    except PermissionError as e:
        seen["net"] = "blocked"
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=2)
        seen["ip"] = "reached"
    except PermissionError:
        seen["ip"] = "blocked"
    except OSError:
        seen["ip"] = "error"
    return {"notes": [repr(seen)]}
'''
    r = ss.validate_script({**SPELL, "code": code, "domains": ["api.example.com"]})
    out = ss.run_code(code, r, {"holdings": {}}, {})
    assert out["ok"], out
    seen = eval(out["result"]["notes"][0])
    assert seen == {"home": False, "env": [], "net": "blocked", "ip": "blocked"}


@BWRAP
def test_secrets_never_reach_the_log(sbox):
    code = 'def run(ctx):\n    print("key is", ctx["secrets"]["TEST_KEY"])\n    return {}\n'
    r = ss.validate_script({**SPELL, "code": code})
    out = ss.run_code(code, r, {}, {"TEST_KEY": "sk-secret-42"})
    assert out["ok"] and "sk-secret-42" not in out["log"] and "***" in out["log"]


@BWRAP
def test_the_watcher_runs_it_publishes_facts_and_orders_through_the_broker(sbox):
    tmp, said = sbox
    sid = spells.fox_create(SPELL, WORDS)["id"]
    b = FakeBroker(scope="any")
    ss.tick(b, POS, QUOTES, log=lambda *a: None, now=NOW)
    assert facts.get("dividend:NVDA", now=NOW)["ex_date"] == "2026-12-11"
    assert facts.get_row("dividend:GDX", now=NOW)["source"] == sid
    assert b.calls == [("sell", "NVDA", 5)]                          # NVDA 100 < 120 * 0.9; GDX is up
    assert any("key ends 42" in t for t in said) and not any("sk-secret" in t for t in said)
    ss.tick(b, POS, QUOTES, log=lambda *a: None, now=NOW)            # not due again within every_min
    assert len(b.calls) == 1
    b2 = FakeBroker(scope="any")                                     # off hours: runs (hours always), never orders
    ss.tick(b2, POS, QUOTES, log=lambda *a: None, now=NIGHT, trading=False)
    assert b2.calls == []


@BWRAP
def test_a_broken_script_is_reported_once(sbox):
    tmp, said = sbox
    spells.fox_create({**SPELL, "code": "def run(ctx):\n    raise RuntimeError('api down')\n"}, WORDS)
    ss.tick(FakeBroker(), POS, QUOTES, log=lambda *a: None, now=NOW)
    ss.tick(FakeBroker(), POS, QUOTES, log=lambda *a: None, now=NOW.replace(hour=18))
    assert sum("api down" in t for t in said) == 1


def test_fact_conditions_and_tide_harvest_read_the_board(sbox):
    facts.publish("CS-1", {"dividend:JEPI": {"ex_date": "2026-12-12", "declared": True, "amount": 0.41,
                                             "source": "polygon"},
                           "score:NVDA": {"value": 7}})        # now: Tide Harvest reads the live board
    r = sr.validate({"name": "Score gate", "kind": "action", "when": [{"block": "fact", "key": "score:{SYM}",
                                                                       "field": "value", "op": ">=", "value": 5}],
                     "then": {"do": "alert", "wake": "score high"}, "targets": "watchlist"})
    ctx = sr.Ctx(now=datetime.now(timezone.utc), quotes=QUOTES, positions=POS)
    assert sr.holds(r, "NVDA", ctx) and not sr.holds(r, "GDX", ctx)
    cal = {"funds": {"JEPI": {"ex_dividend_date": "2027-01-05"}}, "history": {}}
    nx = dividends.lookup(cal, "JEPI", date(2026, 12, 9))  # Robinhood: Jan 5; online: Dec 12
    assert nx["ex_date"] == "2026-12-12" and not nx["estimated"] and nx.get("source", "").startswith("polygon")


def test_the_users_yes_shows_the_whole_code(sbox, monkeypatch):
    from dreadfox import confirmations as cf
    tmp, _ = sbox
    monkeypatch.setattr(cf, "F", tmp / "confirm.json")
    it = cf.prepare("spell_create", {"p": SPELL}, WORDS)
    blob = json.dumps(it)
    assert "def run(ctx)" in blob and "script" in blob
    assert not (game.cfg().get("custom_spells") or {})               # nothing until Yes


class LiveBroker(FakeBroker):
    """A FakeBroker with the reads a script spell may call."""

    def live_account(self):
        return {"cash": 5000.0, "buying_power": 5000.0, "total_value": 15000.0,
                "positions": [{"symbol": "NVDA", "qty": 10, "avg_cost": 120.0, "price": 100.0},
                              {"symbol": "GDX", "qty": 50, "avg_cost": 80.0, "price": 100.0}]}

    def price(self, sym):
        return 100.0

    def quote(self, sym):
        return {"bid": 99.9, "ask": 100.1, "mid": 100.0}

    def historicals(self, sym, interval, span):
        return [{"date": "2026-12-08", "close": 98.0}, {"date": "2026-12-09", "close": 100.0}]

    def open_orders_brief(self):
        return [{"id": "abcdef12-3456", "symbol": "NVDA", "side": "sell", "type": "limit"}]

    def cancel(self, oid, why):
        return self._do("cancel", oid)

    def limit_sell(self, sym, qty, px, why, extended=False, tif="gtc"):
        return self._do("limit_sell", sym, qty, px, extended)


LIVE = '''
import spell
def run(ctx):
    acct = spell.account()
    pos = spell.positions()
    bars = spell.bars("NVDA", "day", "month")
    out = []
    if pos["NVDA"]["price"] < pos["NVDA"]["avg_cost"] and bars[-1]["close"] >= bars[-2]["close"]:
        out.append(spell.sell("NVDA", qty=3, why="bounce below cost"))
    out.append(spell.buy("GDX", dollars=250))
    out.append(spell.limit_sell("GDX", 10, 110))
    out.append(spell.cancel(spell.open_orders()[0]["id"]))
    out.append(spell.trail("GDX", trail_pct=5, pct=50))
    return {"notes": [f"cash {acct['cash']:.0f}; " + " | ".join(r.get("done") or "NO: " + r["error"] for r in out)]}
'''


@BWRAP
def test_an_approved_script_reads_the_account_and_trades_live(sbox):
    tmp, said = sbox
    spells.fox_create({**SPELL, "code": LIVE, "secrets": [], "publishes": [], "max_orders_per_day": 4}, WORDS)
    b = LiveBroker(scope="any")
    ss.tick(b, {}, {}, log=lambda *a: None, now=NOW)
    assert b.calls[:4] == [("sell", "NVDA", 3), ("buy", "GDX", 2), ("limit_sell", "GDX", 10, 110.0, False),
                           ("cancel", "abcdef12-3456")]
    assert len(b.calls) == 4                                      # the 5th is over its approved 4 a day
    note = [t for t in said if "cash 5000" in t][0]
    assert "sold 3 NVDA" in note and "daily limit of 4" in note
    assert sum("Script spell" in t and "sold 3 NVDA" in t for t in said) == 1      # each trade told in chat


@BWRAP
def test_trading_follows_the_approved_design(sbox):
    tmp, said = sbox
    code = 'import spell\ndef run(ctx):\n    return {"notes": [str(spell.sell("NVDA", qty=1))]}\n'
    spells.fox_create({**SPELL, "code": code, "secrets": [], "may_order": False}, WORDS)
    b = LiveBroker(scope="any")
    ss.tick(b, {}, {}, log=lambda *a: None, now=NOW)
    assert b.calls == [] and any("without trading" in t for t in said)
    c = game.cfg()
    c["custom_spells"] = {}                                       # start over with two trading spells
    game.CONFIG.write_text(json.dumps(c))
    ext = spells.fox_create({**SPELL, "code": code, "secrets": [], "order_hours": "extended"}, WORDS)["id"]
    reg = spells.fox_create({**SPELL, "name": "Regular only", "code": code, "secrets": []}, WORDS)["id"]
    evening = datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)   # 17:00 ET: after-hours
    ss.tick(b, {}, {}, log=lambda *a: None, now=evening)
    assert b.calls == [("session_sell", "NVDA", 1)]               # only the extended-hours spell traded
    assert any(reg in t and "outside this spell's approved trading hours" in t for t in said)
    assert ext


@BWRAP
def test_the_foxs_test_run_never_trades(sbox):
    code = 'import spell\ndef run(ctx):\n    return {"notes": [spell.sell("NVDA", pct=50)["done"], str(spell.can_trade())]}\n'
    b = LiveBroker(scope="any")
    b.login = lambda: None
    out = ss.test({**SPELL, "code": code, "secrets": []}, b, now=NOW)
    assert b.calls == [] and "TEST: would sell NVDA" in out and "orders_left" in out
