"""Actions the user can take from any screen (the desktop app, the mobile web app): no Tk here.

  running_session()      (session, since HH:MM) of the Fox's run in progress, else None
  start_manual_loop()    the ▶ Run trading loop button: a full Fox trading loop (session "manual") now
  paused() / set_paused(on)   the kill switch (Pause / Resume)
  forge_now() / hunt_now()    start the Fox's forge / the owl's hunt (tickers still missing a strategy)
"""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from dreadfox import game

HERE = Path(__file__).resolve().parent
KILL = HERE / "KILL"

MANUAL_BRIEF = ("The user pressed Run trading loop in the app: do a full trading loop now. Check everything you "
                "normally do: the account, margin and wards; news for your holdings, open raids and deployed items; "
                "which enchanted items are deployed and whether their item watcher and the virtual-trail service are "
                "still running (raid services, items status, broker vtrails, broker open-orders); the plan; then "
                "make the trades the plan and your rules call for, with the order types this session allows.")


def running_session():
    """(session, since HH:MM) of the Fox's run in progress (state/run_current.json with a live pid), else None."""
    try:
        r = json.loads((game.STATE / "run_current.json").read_text())
        os.kill(int(r["pid"]), 0)
        since = datetime.fromisoformat(r["since"].replace("Z", "+00:00")).astimezone().strftime("%H:%M")
        return r.get("session", "?"), since
    except (OSError, ValueError, KeyError, TypeError):
        return None


def start_manual_loop(by: str = "user", where: str = "the app") -> str:
    """Start a full trading loop now. Returns a message; raises RuntimeError if a run is already going."""
    r = running_session()
    if r:
        raise RuntimeError(f"the Fox is already running ({r[0]} since {r[1]}); try again when it ends")
    trig = game.STATE / f"trigger-manual-{datetime.now():%Y%m%d-%H%M%S}.json"
    trig.write_text(json.dumps([{"type": "manual", "by": by, "note": MANUAL_BRIEF}]))
    subprocess.Popen(["systemd-run", "--user", "--collect", f"--unit=dreadfox-manual-{datetime.now():%Y%m%d%H%M%S}",
                      f"--working-directory={HERE.parent}", "--property=TimeoutStartSec=45min",
                      str(HERE / "run_fox.sh"), "manual", str(trig)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        from dreadfox import chat
        chat.append("system", f"▶ You started a trading loop from {where}; the Fox reports here when it's done.",
                    note=True)
    except Exception:
        pass
    return "trading loop started"


def paused() -> bool:
    return KILL.exists()


def set_paused(on: bool) -> bool:
    if on and not KILL.exists():
        KILL.write_text(f"paused by user {datetime.now().isoformat()}\n")
    elif not on and KILL.exists():
        KILL.unlink()
    return KILL.exists()


def forge_now(why: str = "started by hand") -> bool:
    from dreadfox import warden_study
    return warden_study.launch_forge(why)


def hunt_now() -> str:
    """The owl's hunt for the tickers still missing a strategy (then the forge, as after every hunt)."""
    from dreadfox import brain, warden_study
    try:
        hunting = json.loads(warden_study.STATUS.read_text()).get("state") == "hunting"
    except (OSError, ValueError):
        hunting = False
    if hunting:
        raise RuntimeError("the owl is already hunting")
    subprocess.Popen([sys.executable, "-m", "dreadfox.warden_study", "--force"], cwd=HERE.parent,
                     env=brain.child_env(), start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "hunt started"
