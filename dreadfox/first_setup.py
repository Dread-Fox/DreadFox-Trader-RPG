"""First start on a new computer: what still needs connecting, shown as one checklist in the desktop and the browser.

The installer only installs. Every login happens here, in the app:
  1. Robinhood (Control → Robinhood): once Robinhood accepts the login, the trading account is filled in by itself
     (the individual account when there are several) and the background services start.
  2. Claude (Control → Brain): the Fox thinks with the user's own Claude subscription.
  3. Phone alerts (Control → Alerts): the app makes a private ntfy topic; subscribe to it in the ntfy phone app.
Trading on a new install starts paused (dreadfox/KILL) until the user presses Resume.
"""
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "local.json"
EXAMPLE = ROOT / "local.example.json"
KILL = ROOT / "dreadfox" / "KILL"
UNITS = Path.home() / ".config" / "systemd" / "user"
SERVICES = ["dreadfox-watcher.service", "dreadfox-vtrail.service", "dreadfox-scheduler.timer", "dreadfox-warden.timer"]
_claude = {"ok": False, "at": 0.0}


def _unset(v) -> bool:
    v = str(v or "")
    return not v or v.startswith(("YOUR_", "from ")) or "<random>" in v


def _write(cfg: dict):
    LOCAL.write_text(json.dumps(cfg, indent=2) + "\n")
    os.chmod(LOCAL, 0o600)
    try:
        from rh_individual import local_settings
        local_settings._load.cache_clear()
    except Exception:
        pass


def ensure_local() -> dict:
    """local.json exists and has private phone-alert topics of its own."""
    fresh = not LOCAL.exists()
    cfg = json.loads((EXAMPLE if fresh else LOCAL).read_text())
    if _unset(cfg.get("ntfy_topic")):
        t = "dreadfox-" + secrets.token_hex(6)
        cfg.update(ntfy_topic=t, ntfy_reply_topic=t + "-reply")
        fresh = True
    if fresh:
        _write(cfg)
    return cfg


def claude_ok(max_age: float = 60) -> bool:
    """Signed in to Claude (cached: `claude auth status` takes a moment)."""
    if _claude["ok"] or time.time() - _claude["at"] < max_age:
        return _claude["ok"]
    try:
        from dreadfox import brain
        _claude["ok"] = bool(brain.account_status("main", timeout=15).get("logged_in"))
    except Exception:
        _claude["ok"] = False
    _claude["at"] = time.time()
    return _claude["ok"]


def status() -> dict:
    cfg = ensure_local()
    from dreadfox import rh_link
    rh = rh_link._status_file().get("status") == "connected" and rh_link.SESSION.exists()
    acct = str(cfg.get("trading_account") or "")
    claude = claude_ok()
    return {"robinhood": rh, "account": not _unset(acct), "account_hint": "" if _unset(acct) else "••" + acct[-4:],
            "claude": claude, "alerts_topic": cfg.get("ntfy_topic", ""), "paused": KILL.exists(),
            "done": rh and not _unset(acct) and claude}


def _accounts() -> list:
    """The logged-in Robinhood login's accounts, in a child process (as every loop logs in)."""
    code = ("import json, robin_stocks.robinhood as rh\nfrom rh_individual import broker\nbroker.login()\n"
            "print(json.dumps([{k: a.get(k) for k in ('account_number', 'type', 'brokerage_account_type')}"
            " for a in (rh.load_account_profile(dataType='results') or []) if a.get('account_number')]))")
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=90,
                       stdin=subprocess.DEVNULL)
    return json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 and p.stdout.strip() else []


def start_services() -> bool:
    """Start the background services the installer put in place (never the tunnel). True if any started."""
    if not all((UNITS / s).is_file() for s in SERVICES):
        return False
    off = [s for s in SERVICES if subprocess.run(["systemctl", "--user", "is-enabled", "--quiet", s]).returncode]
    if off:
        subprocess.run(["systemctl", "--user", "enable", "--now", *off], capture_output=True, timeout=60)
    return bool(off)


def after_robinhood_login() -> str:
    """Called when Robinhood accepted a login: fill in the trading account, start the services. Returns a note."""
    cfg, note = ensure_local(), ""
    if _unset(cfg.get("trading_account")):
        accts = _accounts()
        if accts:
            a = next((x for x in accts if (x.get("brokerage_account_type") or "individual") == "individual"), accts[0])
            cfg["trading_account"] = a["account_number"]
            if _unset(cfg.get("mcp_account")):
                cfg["mcp_account"] = a["account_number"]
            _write(cfg)
            note += f" Trading account ••{a['account_number'][-4:]}."
    if start_services():
        note += " Background services started."
    return note


if __name__ == "__main__":
    print(json.dumps(status(), indent=2))
