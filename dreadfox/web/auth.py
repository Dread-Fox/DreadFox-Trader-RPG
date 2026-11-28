"""Temporary password gate for the dev version (replaced later by password + authenticator login).

The password hash lives in local.json ("web_user", "web_pw_hash", "web_pw_salt"); never the password.
Change it:  .venv/bin/python -m dreadfox.web.auth set
"""
import base64
import getpass
import hashlib
import json
import secrets
import sys
import time
from pathlib import Path

LOCAL = Path(__file__).resolve().parents[2] / "local.json"
ITER = 240_000
_fails: dict = {}                       # ip -> [timestamps]
MAX_FAILS, WINDOW = 10, 15 * 60


def _hash(pw: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ITER).hex()


def _local() -> dict:
    return json.loads(LOCAL.read_text())


def set_password(user: str, pw: str):
    d = _local()
    salt = secrets.token_bytes(16)
    d.update({"web_user": user, "web_pw_salt": salt.hex(), "web_pw_hash": _hash(pw, salt)})
    LOCAL.write_text(json.dumps(d, indent=2) + "\n")
    LOCAL.chmod(0o600)


def locked_out(ip: str) -> bool:
    now = time.time()
    _fails[ip] = [t for t in _fails.get(ip, []) if now - t < WINDOW]
    return len(_fails[ip]) >= MAX_FAILS


def check(header: str | None, ip: str) -> bool:
    if locked_out(ip):
        return False
    ok = False
    if header and header.startswith("Basic "):
        try:
            user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
            d = _local()
            ok = (secrets.compare_digest(user, d.get("web_user", "")) and
                  secrets.compare_digest(_hash(pw, bytes.fromhex(d["web_pw_salt"])), d["web_pw_hash"]))
        except Exception:
            ok = False
    if not ok and header:
        _fails.setdefault(ip, []).append(time.time())
    return ok


if __name__ == "__main__":
    if sys.argv[1:] == ["set"]:
        u = input("username: ").strip() or "fox"
        p = getpass.getpass("new password: ")
        if len(p) < 12:
            sys.exit("use at least 12 characters")
        set_password(u, p)
        print("saved (hash only) to local.json")
