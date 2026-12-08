"""The Robinhood broker link: its status, log in (your Robinhood email and password, then a code Robinhood texts or
emails, or an approval in the Robinhood app) and log out. Shared by Control → Robinhood in the desktop and the browser
apps.

The login itself runs `python -m rh_individual.broker login` in a child process (the same login every loop uses). The
password goes to it in the environment, never on a command line, and is never logged or returned. It is saved to
the private credentials file only after Robinhood accepted it, so the loops can renew the session by themselves.
Log out revokes the session at Robinhood, deletes the saved one and forgets the saved email and password.
"""
import json
import os
import pickle
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from dreadfox import game

SESSION_DIR = Path.home() / ".config" / "rh_individual"
CREDENTIALS = SESSION_DIR / "credentials.env"
SESSION = SESSION_DIR / "robinhoodsession.pickle"
STATUS = game.STATE / "rh_status.json"
ROOT = Path(__file__).resolve().parent.parent
CLIENT_ID = "c82SH0WZOsabOXGP2sxqcj34FxkvfnWRZBKlBjFS"   # Robinhood's web client (as robin_stocks logs in)
CMD = [sys.executable, "-m", "rh_individual.broker", "login"]      # the loops' own login (tests swap it)
TIMEOUT_S = 300                                            # a login waiting for a code or an approval gives up
JOBS: dict = {}
_lock = threading.Lock()


# ---------------- what is saved ----------------

def _read_creds() -> dict:
    out = {}
    try:
        for line in CREDENTIALS.read_text().splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def _write_creds(updates: dict):
    """Set (value) or remove (None) RH_* keys, keeping every other line (comments, the authenticator key)."""
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(SESSION_DIR, 0o700)
    lines = CREDENTIALS.read_text().splitlines() if CREDENTIALS.exists() else [
        "# Robinhood login for the Dread Fox (individual account). Readable only by you."]
    left = dict(updates)
    out = []
    for line in lines:
        k = line.split("=", 1)[0].strip() if "=" in line and not line.strip().startswith("#") else None
        if k in left:
            v = left.pop(k)
            if v is not None:
                out.append(f"{k}={v}")
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in left.items() if v is not None]
    tmp = CREDENTIALS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, CREDENTIALS)
    os.chmod(CREDENTIALS, 0o600)


def mask(email: str) -> str:
    """ka•••@gmail.com: enough to tell which login is saved, not the whole address."""
    if not email:
        return ""
    name, at, dom = email.partition("@")
    return (name[:2] + "•••" if len(name) > 2 else name[:1] + "•••") + at + dom


def _status_file() -> dict:
    try:
        return json.loads(STATUS.read_text())
    except (OSError, ValueError):
        return {}


def _set_status(status: str, detail: str = "", by: str = "app"):
    game.STATE.mkdir(exist_ok=True)
    STATUS.write_text(json.dumps({"status": status, "detail": detail[:200], "by": by,
                                  "ts": datetime.now().astimezone().isoformat(timespec="seconds")}))


# ---------------- status ----------------

def check() -> dict:
    """Is the saved session accepted right now? A read-only call; never starts a login."""
    import requests
    try:
        d = pickle.load(open(SESSION, "rb"))
    except Exception:
        return {"status": "needs_login", "detail": "no saved session"}
    try:
        r = requests.get("https://api.robinhood.com/positions/?nonzero=true", timeout=15,
                         headers={"Authorization": f"{d['token_type']} {d['access_token']}"})
    except requests.RequestException as e:
        return {"status": "offline", "detail": f"no network: {type(e).__name__}"}
    except Exception as e:
        return {"status": "needs_login", "detail": f"{type(e).__name__}: {e}"}
    if r.status_code == 200:
        return {"status": "connected", "detail": ""}
    return {"status": "needs_login", "detail": f"session refused (HTTP {r.status_code})"}


def info(live: bool = True) -> dict:
    """Everything the sub menu shows. Never the password or the authenticator key."""
    c = _read_creds()
    st = check() if live else {}
    last = _status_file()
    age = None
    if SESSION.exists():
        age = datetime.fromtimestamp(SESSION.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    return {**st, "checked": datetime.now().astimezone().isoformat(timespec="seconds") if live else None,
            "email": mask(c.get("RH_USERNAME", "")), "password_saved": bool(c.get("RH_PASSWORD")),
            "authenticator": bool(c.get("RH_TOTP_SECRET")),
            "method": ("authenticator app: codes are filled in automatically" if c.get("RH_TOTP_SECRET")
                       else "a code Robinhood texts or emails you, or an approval in the Robinhood app"),
            "session_saved": SESSION.exists(), "session_since": age,
            "last": {k: last.get(k) for k in ("status", "detail", "by", "ts")} if last else None,
            "busy": any(j["state"] in ("starting", "code", "approve") for j in JOBS.values())}


# ---------------- log in ----------------

def login_start(email: str = "", password: str = "", by: str = "app") -> dict:
    """Log the broker in. With an email and password: those (saved once Robinhood accepts them); without: the saved
    ones. Returns {id, state}; follow it with login_poll(id) and, when state is "code", login_code(id, code)."""
    email, password = (email or "").strip(), password or ""
    saved = _read_creds()
    if bool(email) != bool(password):
        raise ValueError("enter both your Robinhood email and password (or neither, to use the saved ones)")
    if not email and not (saved.get("RH_USERNAME") and saved.get("RH_PASSWORD")):
        raise ValueError("no saved Robinhood login: enter your Robinhood email and password")
    with _lock:
        if any(j["state"] in ("starting", "code", "approve") for j in JOBS.values()):
            raise ValueError("a Robinhood login is already in progress")
        jid = uuid.uuid4().hex[:8]
        job = {"id": jid, "state": "starting", "kind": "", "message": "Logging in to Robinhood…",
               "started": time.time(), "by": by}
        JOBS[jid] = job
    env = {k: v for k, v in os.environ.items() if not k.startswith("RH_")}
    env.update({k: v for k, v in saved.items() if k.startswith("RH_")})
    if email:
        env.update(RH_USERNAME=email, RH_PASSWORD=password)
    env["PYTHONUNBUFFERED"] = "1"
    # a stored session would be reused as it is: move it aside so these details are really used (back on failure)
    backup = SESSION.with_suffix(".bak")
    if email and SESSION.exists():
        os.replace(SESSION, backup)
    proc = subprocess.Popen(CMD, cwd=ROOT, env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    job["_proc"] = proc

    def watch_clock():
        while proc.poll() is None:
            if time.time() - job["started"] > TIMEOUT_S:
                job["timed_out"] = True
                proc.kill()
                return
            time.sleep(1)

    def reader():
        buf = ""
        while True:
            ch = proc.stdout.read(1)
            if not ch:
                break
            buf += ch.decode(errors="replace")
            low = buf.lower()
            if "verification code sent" in low and low.rstrip().endswith(":"):
                job.update(state="code", kind="SMS" if "sms" in low[-120:] else "email",
                           message="Robinhood sent you a verification code. Enter it below.")
                buf = ""
            elif "check robinhood app" in low:
                job.update(state="approve", message="Approve this login in the Robinhood app on your phone.")
                buf = ""
        ok = proc.wait() == 0
        tail = buf.strip().splitlines()[-1][:200] if buf.strip() else ""
        if ok:
            backup.unlink(missing_ok=True)
            if email:
                _write_creds({"RH_USERNAME": email, "RH_PASSWORD": password})
            _set_status("connected", "", by)
            extra = ""
            try:                                          # a new computer: the trading account and the services
                from dreadfox import first_setup
                extra = first_setup.after_robinhood_login()
            except Exception as e:
                extra = f" (couldn't finish setup: {type(e).__name__}: {e})"[:200]
            job.update(state="done", message="Linked: Robinhood accepted the login and the session is saved." + extra)
        else:
            if backup.exists() and not SESSION.exists():
                os.replace(backup, SESSION)               # the old session stays as it was
            why = "no code or approval within 5 minutes" if job.get("timed_out") else (
                tail or "Robinhood refused the login")
            job.update(state="failed", message=f"Login failed: {why}")
        job.pop("_proc", None)

    threading.Thread(target=reader, daemon=True).start()
    threading.Thread(target=watch_clock, daemon=True).start()
    return login_poll(jid)


def login_code(jid: str, code: str) -> dict:
    job = JOBS.get(jid)
    if not job or job["state"] != "code" or not job.get("_proc"):
        raise ValueError("this login is not waiting for a code")
    code = "".join(ch for ch in str(code) if ch.isalnum())[:12]
    if not code:
        raise ValueError("enter the code Robinhood sent you")
    job.update(state="starting", message="Code sent; finishing the login…")
    job["_proc"].stdin.write((code + "\n").encode())
    job["_proc"].stdin.flush()
    return login_poll(jid)


def login_poll(jid: str) -> dict:
    job = JOBS.get(jid)
    if not job:
        return {"id": jid, "state": "unknown", "message": "no such login"}
    return {k: job[k] for k in ("id", "state", "kind", "message")}


# ---------------- log out ----------------

def logout(by: str = "app") -> dict:
    """Unlink the broker: revoke the session at Robinhood, delete the saved session and forget the saved email and
    password (the authenticator key stays). Loops then can't trade until you log in again."""
    revoked = False
    try:
        d = pickle.load(open(SESSION, "rb"))
        import requests
        r = requests.post("https://api.robinhood.com/oauth2/revoke_token/", timeout=15,
                          data={"client_id": CLIENT_ID, "token": d["access_token"]})
        revoked = r.status_code in (200, 204)
    except Exception:
        pass
    for p in (SESSION, SESSION.with_suffix(".bak")):
        p.unlink(missing_ok=True)
    _write_creds({"RH_USERNAME": None, "RH_PASSWORD": None})
    try:
        import rh_individual.broker as broker
        broker.reset_login()
    except Exception:
        pass
    _set_status("needs_login", "logged out", by)
    return {"ok": True, "revoked": revoked}
