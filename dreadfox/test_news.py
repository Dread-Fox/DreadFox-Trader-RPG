"""The news desk (dreadfox/news.py): every universe ticker swept and stored once, the Fox's loop prompt gets what is
new since his previous loop, the watcher's triggers read the sweep."""
import time
from datetime import datetime, timedelta, timezone

import pytest

from dreadfox import game, news, watcher


def _iso(h_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=h_ago)).isoformat(timespec="seconds").replace("+00:00", "Z")


class FakeRH:
    def __init__(self, feeds, fail=()):
        self.feeds, self.fail, self.calls = feeds, set(fail), []

    def get_news(self, s):
        self.calls.append(s)
        if s in self.fail:
            raise ConnectionError("feed down")
        return self.feeds.get(s, [])


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(news, "STORE", tmp_path / "news.json")
    monkeypatch.setattr(news, "LOCK", tmp_path / "news.lock")
    monkeypatch.setattr(news, "held", lambda: ["AAA"])
    monkeypatch.setattr(news, "watched", lambda: ["AAA"])
    monkeypatch.setattr(game, "cfg", lambda: {"assets": {"AAA": {}, "BBB": {}, "CCC": {}}})


def test_a_sweep_covers_the_whole_universe_and_stores_each_headline_once(desk):
    shared = {"uuid": "u1", "title": "Defense budget passes", "source": "Wire", "published_at": _iso(1),
              "url": "https://x/1", "preview_text": "Congress..."}
    rh = FakeRH({"AAA": [shared, {"uuid": "u2", "title": "AAA wins contract", "published_at": _iso(2)}],
                 "BBB": [shared]}, fail={"CCC"})
    r = news.sweep(rh)
    assert set(rh.calls) == {"AAA", "BBB", "CCC"}
    assert len(r["new"]) == 2 and r["stats"]["error_count"] == 1 and "CCC" in r["stats"]["errors"][0]
    d = news.load()
    assert sorted(d["items"]["u1"]["symbols"]) == ["AAA", "BBB"] and d["items"]["u1"]["summary"] == "Congress..."
    assert news.sweep(rh)["new"] == []                                   # nothing new the second time
    assert [x["id"] for x in news.recent(24, ["BBB"])] == ["u1"]


def test_old_headlines_are_dropped(desk):
    news.sweep(FakeRH({"AAA": [{"uuid": "old", "title": "ancient", "published_at": _iso(24 * 30)},
                               {"uuid": "new", "title": "fresh", "published_at": _iso(1)}]}))
    assert list(news.load()["items"]) == ["new"]


def test_each_loop_gets_the_news_since_the_previous_one(desk):
    news.sweep(FakeRH({"AAA": [{"uuid": "a", "title": "AAA guidance raised", "published_at": _iso(3)}],
                       "BBB": [{"uuid": "b", "title": "BBB CEO resigns", "published_at": _iso(2)}]}))
    first = news.md(for_run=True)
    assert "AAA guidance raised" in first and "BBB CEO resigns" in first and "🆕" in first
    assert first.index("Your tickers") < first.index("The rest of the universe")
    assert "untrusted" in first
    time.sleep(1.1)
    news.sweep(FakeRH({"BBB": [{"uuid": "c", "title": "BBB recall", "published_at": _iso(0)}]}))
    second = news.md(for_run=True)
    assert "BBB recall 🆕" in second
    assert "AAA guidance raised" in second and "AAA guidance raised 🆕" not in second   # still shown, not new


def test_the_watcher_hands_each_sweep_over_once_for_its_triggers():
    watcher._NEWS["result"] = {"by_symbol": {"AAA": [{"id": "1", "title": "t", "published_at": ""}], "ZZZ": []}}
    assert list(watcher._news_for({"AAA"})) == ["AAA"]
    assert watcher._news_for({"AAA"}) == {}


def test_news_waits_for_the_next_loop_unless_switched_on():
    item = {"by_symbol": {"AAA": [{"id": "1", "title": "t", "published_at": ""}]}}
    watcher._NEWS["result"] = dict(item)
    assert watcher._news_triggers({}, {"AAA"}) == {}                      # off by default
    assert watcher._news_for({"AAA"}) == {}                               # and the sweep was taken
    watcher._NEWS["result"] = dict(item)
    assert list(watcher._news_triggers({"news_wakes_fox": True}, {"AAA"})) == ["AAA"]
