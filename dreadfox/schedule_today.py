"""Plan today's Dread Fox sessions from the real market calendar (holidays, half days).

Runs each weekday morning (dreadfox-scheduler.timer). Uses Robinhood's NYSE hours:
  premarket = open  - 45 min      open  = open + 10 min
  preclose  = close - 30 min      close = close + 10 min
Closed days: no sessions. Half days: everything shifts with the early close.
Each session becomes a one-shot transient systemd timer (systemd-run --user).

  python -m dreadfox.schedule_today            schedule today's sessions
  python -m dreadfox.schedule_today --dry-run  only print the plan
  python -m dreadfox.schedule_today --date 2026-11-27 --dry-run
"""
import argparse
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "run_fox.sh"
OFFSETS = {"premarket": ("opens_at", -45), "open": ("opens_at", 10),
           "preclose": ("closes_at", -30), "close": ("closes_at", 10)}


def plan_for(hours: dict) -> dict:
    if not hours or not hours.get("is_open"):
        return {}
    out = {}
    for s, (field, mins) in OFFSETS.items():
        t = datetime.fromisoformat(hours[field].replace("Z", "+00:00")) + timedelta(minutes=mins)
        out[s] = t.astimezone()                      # local time (America/Denver)
    return out


def wait_for_network(host="api.robinhood.com", timeout_s=900) -> None:
    """After a boot/resume the timer can fire before DNS works; wait instead of failing the day."""
    import socket, time
    deadline = time.time() + timeout_s
    while True:
        try:
            socket.getaddrinfo(host, 443)
            return
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(15)


def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--date", default=date.today().isoformat())
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    import robin_stocks.robinhood as rh
    import rh_individual.broker as broker
    wait_for_network()
    broker.login()
    hours = rh.get_market_hours("XNYS", a.date)
    plan = plan_for(hours)
    if not plan:
        print(f"{a.date}: market closed, no sessions")
        if not a.dry_run:
            subprocess.run([sys.executable, "-m", "dreadfox.widget", "set-state", "idle",
                            "Market closed today; resting in the den."], cwd=HERE.parent)
        return 0
    half = datetime.fromisoformat(hours["closes_at"].replace("Z", "+00:00")).astimezone().hour < 13
    print(f"{a.date}: open {plan['open']:%H:%M} close-based {plan['preclose']:%H:%M}"
          + ("  (EARLY CLOSE)" if half else ""))
    now = datetime.now().astimezone()
    for s, t in plan.items():
        line = f"  {s:9} {t:%Y-%m-%d %H:%M %Z}"
        if t <= now:
            print(line + "  (already past, skipped)")
            continue
        print(line)
        if not a.dry_run:
            subprocess.run(["systemd-run", "--user", "--collect",
                            f"--unit=dreadfox-{s}-{t:%Y%m%d}",
                            f"--on-calendar={t:%Y-%m-%d %H:%M:%S}",
                            "--timer-property=AccuracySec=1min",
                            f"--property=TimeoutStartSec=45min",
                            str(RUNNER), s], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
