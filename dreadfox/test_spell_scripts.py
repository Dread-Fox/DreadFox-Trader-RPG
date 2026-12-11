"""Script spells (the user's rule, 2026-12-10): the Fox writes Python tools that use outside APIs, sandboxed, pinned
to the exact code the user said Yes to; they publish shared facts and ask for orders that go through the broker."""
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
    assert r["max_orders_per_day"] == 3 and r["timeout_s"] == 30 and r["publishes"] == ["dividend:"]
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
