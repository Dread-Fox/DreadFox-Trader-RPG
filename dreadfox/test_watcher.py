from datetime import datetime, timedelta

from dreadfox.watcher import evaluate, allowed, _band
from dreadfox.game import cfg

C = cfg()


def kinds(tr):
    return sorted((t["kind"], t["symbol"]) for t in tr)


def test_band():
    assert _band(2.9, 3, 2) == 0 and _band(3.1, 3, 2) == 1 and _band(5.2, 3, 2) == 2 and _band(-4, 3, 2) == -1


def test_move_fires_once_per_band_and_again_on_next_step():
    st = {}
    q = lambda p: {"AGQ": {"price": p, "prev_close": 100.0}}
    assert kinds(evaluate(st, C, q(102), {}, [], {})) == []
    assert kinds(evaluate(st, C, q(103.5), {}, [], {})) == [("move", "AGQ")]
    assert kinds(evaluate(st, C, q(104), {}, [], {})) == []            # same band
    assert kinds(evaluate(st, C, q(105.2), {}, [], {})) == [("move", "AGQ")]
    assert kinds(evaluate(st, C, q(96.5), {}, [], {})) == [("move", "AGQ")]   # flipped to a drop


def test_pnl_marks():
    st = {}
    pos = {"AU": {"qty": 4, "avg_cost": 100.0}}
    q = lambda p: {"AU": {"price": p, "prev_close": p}}
    assert kinds(evaluate(st, C, q(104), pos, [], {})) == []
    assert kinds(evaluate(st, C, q(105.5), pos, [], {})) == [("pnl", "AU")]
    assert kinds(evaluate(st, C, q(107), pos, [], {})) == []
    assert kinds(evaluate(st, C, q(110.5), pos, [], {})) == [("pnl", "AU")]


BLOOD = {**C, "iron_purse": {**C["iron_purse"], "enabled": False}}
OATH = {**C, "iron_purse": {**C["iron_purse"], "enabled": True}}


def test_raid_triggers_blood_price():
    raids = [{"trade_id": "R-1", "symbol": "AGQ", "qty": 5, "entry": 100.0, "stop": 97.0, "trailing": False}]
    pos = {"AGQ": {"qty": 5, "avg_cost": 100.0}}
    st = {}
    q = lambda p: {"AGQ": {"price": p, "prev_close": p}}
    assert ("near_stop", "AGQ") in kinds(evaluate(st, BLOOD, q(97.8), pos, raids, {}))
    assert ("goal", "AGQ") in kinds(evaluate(st, BLOOD, q(106.1), pos, raids, {}))
    assert ("vanished", "AGQ") in kinds(evaluate(st, BLOOD, q(96), {}, raids, {}))


def test_raid_triggers_iron_purse():
    """Under the Oath: no trailing-goal wake-up (the ratchet handles gains), no near-stop without a stop."""
    raids = [{"trade_id": "R-1", "symbol": "AGQ", "qty": 5, "entry": 100.0, "stop": None, "trailing": False}]
    pos = {"AGQ": {"qty": 5, "avg_cost": 100.0}}
    st = {}
    q = lambda p: {"AGQ": {"price": p, "prev_close": p}}
    assert kinds(evaluate(st, OATH, q(97.8), pos, raids, {})) == []
    assert ("goal", "AGQ") not in kinds(evaluate(st, OATH, q(106.1), pos, raids, {}))
    assert ("vanished", "AGQ") in kinds(evaluate(st, OATH, q(96), {}, raids, {}))


def test_news_first_poll_is_baseline():
    st = {}
    n1 = {"AGQ": [{"id": "a", "title": "old story", "published_at": ""}]}
    assert evaluate(st, C, {}, {}, [], n1) == []
    n2 = {"AGQ": n1["AGQ"] + [{"id": "b", "title": "Silver spikes on supply news", "published_at": ""}]}
    tr = evaluate(st, C, {}, {}, [], n2)
    assert kinds(tr) == [("news", "AGQ")] and tr[0]["headlines"] == ["Silver spikes on supply news"]


def test_rate_limits():
    now = datetime.now().astimezone()
    t = {"kind": "move", "symbol": "AGQ"}
    assert allowed({}, C, t, now)
    st = {"last_run": (now - timedelta(minutes=5)).isoformat()}
    assert not allowed(st, C, t, now)                                   # too soon after last run
    st = {"runs_today": 12}
    assert not allowed(st, C, t, now)                                   # daily cap
    st = {"cooldown": {"move:AGQ": (now - timedelta(minutes=10)).isoformat()}}
    assert not allowed(st, C, t, now) and allowed(st, C, {"kind": "news", "symbol": "AGQ"}, now)
