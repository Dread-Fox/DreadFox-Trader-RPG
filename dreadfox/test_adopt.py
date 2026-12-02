"""One pool of shares: what the user buys becomes the Fox's to manage (adopted into his journal at their cost)."""
from dreadfox import acquired, raid


def test_user_shares_are_adopted_after_two_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(raid, "ADOPT_SEEN", tmp_path / "seen.json")
    monkeypatch.setattr(raid, "STATE", tmp_path)
    journal = {"NVDA": {"Fox Classic": 2}}                         # the Fox bought 2 NVDA; the rest is the user's
    opened = []

    def rec(sym, qty, entry, stop, oid, rationale=""):
        opened.append((sym, qty, entry, rationale))
        journal.setdefault(sym, {})[acquired.label_for(rationale)] = qty
        return f"R-{len(opened)}"
    monkeypatch.setattr(raid, "record_open", rec)
    monkeypatch.setattr(acquired, "fox_lots", lambda journal_=None: journal)
    pos = {"MU": {"qty": 11, "avg_cost": 714.69}, "NVDA": {"qty": 9, "avg_cost": 154.92}}
    assert raid.adopt_user_shares(pos, now=1000) == []              # first sighting: wait (a fill may be unrecorded)
    assert raid.adopt_user_shares(pos, now=1060) == []              # too soon
    out = raid.adopt_user_shares(pos, now=1200)
    assert {(a["symbol"], a["qty"], a["entry"]) for a in out} == {("MU", 11, 714.69), ("NVDA", 7, 154.92)}
    assert all(r.startswith(raid.ADOPTED) for *_, r in opened)
    assert raid.adopt_user_shares(pos, now=2000) == [] and len(opened) == 2   # nothing left to adopt
    a = acquired.acquisition("MU", 11, journal)                    # still shown as bought by the user
    assert a["master"] and a["label"] == acquired.MASTER and a["user"] == 0


def test_a_fox_buy_recorded_between_checks_is_not_adopted(tmp_path, monkeypatch):
    monkeypatch.setattr(raid, "ADOPT_SEEN", tmp_path / "seen.json")
    monkeypatch.setattr(raid, "STATE", tmp_path)
    journal = {}
    monkeypatch.setattr(acquired, "fox_lots", lambda journal_=None: journal)
    monkeypatch.setattr(raid, "record_open", lambda *a, **k: (_ for _ in ()).throw(AssertionError("adopted")))
    pos = {"KTOS": {"qty": 12, "avg_cost": 31.26}}
    raid.adopt_user_shares(pos, now=1000)                           # filled, not yet in the journal
    journal["KTOS"] = {"Fox Classic": 12}                           # ... the Fox records it
    assert raid.adopt_user_shares(pos, now=1300) == []
