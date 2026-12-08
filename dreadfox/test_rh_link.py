"""Control → Robinhood: the broker link's log in / log out (no real Robinhood calls)."""
import os
import stat
import sys
import time

import pytest

from dreadfox import rh_link

FAKE = r'''
import os, sys
if os.environ.get("RH_PASSWORD") != "right":
    print("Login failed. Check credentials and try again."); sys.exit(1)
print("Verification code sent to your device.")
sys.stdout.write("Enter the sms verification code sent to your device: "); sys.stdout.flush()
code = sys.stdin.readline().strip()
if code != "123456":
    print("bad code"); sys.exit(1)
open(os.environ["FAKE_SESSION"], "w").write("session")
print("logged in")
'''


@pytest.fixture
def box(tmp_path, monkeypatch):
    d = tmp_path / "rh"
    d.mkdir()
    monkeypatch.setattr(rh_link, "SESSION_DIR", d)
    monkeypatch.setattr(rh_link, "CREDENTIALS", d / "credentials.env")
    monkeypatch.setattr(rh_link, "SESSION", d / "robinhoodsession.pickle")
    monkeypatch.setattr(rh_link, "STATUS", tmp_path / "rh_status.json")
    script = tmp_path / "fake_login.py"
    script.write_text(FAKE)
    monkeypatch.setattr(rh_link, "CMD", [sys.executable, str(script)])
    monkeypatch.setenv("FAKE_SESSION", str(d / "robinhoodsession.pickle"))
    rh_link.JOBS.clear()
    return d


def _wait(jid, states, t=10):
    end = time.time() + t
    while time.time() < end:
        r = rh_link.login_poll(jid)
        if r["state"] in states:
            return r
        time.sleep(0.05)
    raise AssertionError(rh_link.login_poll(jid))


def test_credentials_keep_other_lines_and_stay_private(box):
    (box / "credentials.env").write_text("# mine\nRH_USERNAME=old@x.com\nRH_PASSWORD=old\nRH_TOTP_SECRET=ABC\n")
    rh_link._write_creds({"RH_USERNAME": "new@x.com", "RH_PASSWORD": "pw"})
    txt = (box / "credentials.env").read_text()
    assert "# mine" in txt and "RH_TOTP_SECRET=ABC" in txt and "RH_USERNAME=new@x.com" in txt and "old" not in txt
    assert stat.S_IMODE(os.stat(box / "credentials.env").st_mode) == 0o600
    rh_link._write_creds({"RH_USERNAME": None, "RH_PASSWORD": None})
    assert rh_link._read_creds() == {"RH_TOTP_SECRET": "ABC"}


def test_mask_and_info_never_show_the_password(box, monkeypatch):
    rh_link._write_creds({"RH_USERNAME": "kaito@example.com", "RH_PASSWORD": "s3cret"})
    assert rh_link.mask("kaito@example.com") == "ka•••@example.com"
    i = rh_link.info(live=False)
    assert i["email"] == "ka•••@example.com" and i["password_saved"] and "s3cret" not in str(i)
    assert "texts or emails" in i["method"]


def test_login_with_a_code_saves_the_login(box):
    r = rh_link.login_start("me@x.com", "right", by="test")
    r = _wait(r["id"], ("code",))
    assert r["kind"] == "SMS"
    rh_link.login_code(r["id"], "123 456")                       # spaces are dropped
    r = _wait(r["id"], ("done", "failed"))
    assert r["state"] == "done" and "right" not in str(r)
    assert rh_link._read_creds() == {"RH_USERNAME": "me@x.com", "RH_PASSWORD": "right"}
    assert rh_link._status_file()["status"] == "connected"


def test_a_refused_login_saves_nothing_and_keeps_the_old_session(box):
    rh_link._write_creds({"RH_USERNAME": "old@x.com", "RH_PASSWORD": "old"})
    (box / "robinhoodsession.pickle").write_text("old session")
    r = _wait(rh_link.login_start("me@x.com", "wrong")["id"], ("done", "failed"))
    assert r["state"] == "failed" and "Login failed" in r["message"]
    assert rh_link._read_creds()["RH_USERNAME"] == "old@x.com"
    assert (box / "robinhoodsession.pickle").read_text() == "old session"


def test_login_needs_both_fields_or_a_saved_login(box):
    with pytest.raises(ValueError, match="both"):
        rh_link.login_start("me@x.com", "")
    with pytest.raises(ValueError, match="no saved Robinhood login"):
        rh_link.login_start()


def test_logout_forgets_the_session_and_the_login(box, monkeypatch):
    rh_link._write_creds({"RH_USERNAME": "me@x.com", "RH_PASSWORD": "pw", "RH_TOTP_SECRET": "ABC"})
    (box / "robinhoodsession.pickle").write_text("not a pickle")   # revoking fails quietly
    r = rh_link.logout(by="test")
    assert r["ok"] and not (box / "robinhoodsession.pickle").exists()
    assert rh_link._read_creds() == {"RH_TOTP_SECRET": "ABC"}
    assert rh_link._status_file()["detail"] == "logged out"


def test_both_apps_have_the_sub_menu():
    from pathlib import Path
    from dreadfox import control_panel
    assert "Robinhood" in control_panel.TABS
    js = (Path(__file__).parent / "web" / "app.js").read_text()
    assert 'sub === "Robinhood"' in js and "robinhood/login" in js
