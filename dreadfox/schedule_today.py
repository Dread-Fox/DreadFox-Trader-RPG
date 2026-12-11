"""Book today's Dread Fox sessions from config.json "sessions" (Control -> Sessions) and the market calendar.

Runs every day at 00:05 (dreadfox-scheduler.timer), and again whenever the user saves the Sessions page (--replan).
Each scheduled session that runs today (its days, its "runs on" rule, enabled) becomes a one-shot transient systemd
timer (systemd-run --user) named dreadfox-<session>-<YYYYMMDD>; a repeating session (every N minutes, like the
intraday check) gets one per run, dreadfox-<session>-<YYYYMMDD>-<HHMM>, and a repeat skips itself when another run is
still going (DREADFOX_SKIP_IF_BUSY) instead of queueing behind it. Times are either a Mountain clock time or minutes
from Robinhood's NYSE open/close (holidays: none of those; half days: they shift with the early close).
The built-ins: premarket open-45, open open+10, preclose close-30, close close+10, overnight Sun 18:15 before a
trading Monday. (The Warden's hunt has its own hourly timer, dreadfox-warden.timer.)

  python -m dreadfox.schedule_today            book today's sessions
  python -m dreadfox.schedule_today --replan   cancel today's booked timers that have not fired, then book again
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


def booked_today(day: date) -> list:
    """Today's booked session timers (dreadfox-<session>-<YYYYMMDD>.timer) that are still waiting."""
    out = subprocess.run(["systemctl", "--user", "list-units", "--all", "--plain", "--no-legend",
                          f"dreadfox-*-{day:%Y%m%d}.timer", f"dreadfox-*-{day:%Y%m%d}-*.timer"], capture_output=True, text=True).stdout
    return [ln.split()[0] for ln in out.splitlines() if ln.strip()]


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
    p.add_argument("--replan", action="store_true", help="cancel today's waiting timers and book them again")
    a = p.parse_args(argv)
    import robin_stocks.robinhood as rh
    import rh_individual.broker as broker
    from dreadfox import game, sessions
    day = date.fromisoformat(a.date)
    wait_for_network()
    broker.login()
    if not a.dry_run and not a.replan:              # every ticker's next ex-dividend date (Control -> Sectors)
        try:
            from dreadfox import dividends
            dividends.refresh_all()
        except Exception as e:
            print(f"  dividend dates not refreshed: {type(e).__name__}: {e}")
    hours = rh.get_market_hours("XNYS", day.isoformat()) or {}
    nxt = rh.get_market_hours("XNYS", (day + timedelta(days=1)).isoformat()) or {}
    plan = sessions.plan_runs(game.cfg().get("sessions", {}), day, hours, nxt)
    repeating = {n for n, m in sessions.normalize(game.cfg().get("sessions", {})).items()
                 if isinstance(m, dict) and m.get("every")}
    if hours.get("is_open"):
        half = datetime.fromisoformat(hours["closes_at"].replace("Z", "+00:00")).astimezone(sessions.MT).hour < 13
        print(f"{day}: market open {datetime.fromisoformat(hours['opens_at'].replace('Z', '+00:00')).astimezone():%H:%M}"
              f"-{datetime.fromisoformat(hours['closes_at'].replace('Z', '+00:00')).astimezone():%H:%M}"
              + ("  (EARLY CLOSE)" if half else ""))
    else:
        print(f"{day}: market closed" + ("; it opens tomorrow" if nxt.get("is_open") else ""))
    if a.replan and not a.dry_run:
        for unit in booked_today(day):
            subprocess.run(["systemctl", "--user", "stop", unit], check=False)
            print(f"  cancelled {unit}")
    if not plan:
        print("  no sessions today")
        if not a.dry_run and not a.replan and not hours.get("is_open"):
            subprocess.run([sys.executable, "-m", "dreadfox.widget", "set-state", "idle",
                            "Market closed today; resting in the den."], cwd=HERE.parent)
        return 0
    now = datetime.now().astimezone()
    for s, t in plan:
        line = f"  {s:10} {t:%Y-%m-%d %H:%M %Z}"
        if t <= now:
            print(line + "  (already past, skipped)")
            continue
        print(line)
        if not a.dry_run:
            rep = s in repeating
            subprocess.run(["systemd-run", "--user", "--collect", f"--working-directory={HERE.parent}",
                            f"--unit=dreadfox-{s}-{t:%Y%m%d}" + (f"-{t:%H%M}" if rep else ""),
                            *(["--setenv=DREADFOX_SKIP_IF_BUSY=1"] if rep else []),
                            f"--on-calendar={t:%Y-%m-%d %H:%M:%S}",
                            "--timer-property=AccuracySec=1min",
                            f"--property=TimeoutStartSec=45min",
                            str(RUNNER), s], check=False)
    return 0


def replan_soon() -> None:
    """After the user saves the Sessions page: book today again in the background (detached from the app)."""
    import time
    subprocess.Popen(["systemd-run", "--user", "--collect", f"--unit=dreadfox-replan-{int(time.time())}",
                      f"--working-directory={HERE.parent}", sys.executable, "-m", "dreadfox.schedule_today",
                      "--replan"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
