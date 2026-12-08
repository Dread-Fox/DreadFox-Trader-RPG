"""The Fox's sessions: when each loop runs and what it is for (config.json "sessions"; Control → Sessions).

Two kinds:
- scheduled: booked by the scheduler (schedule_today.py, every day at 00:05) as one-shot timers for the day.
  The four built-in day sessions (premarket, open, preclose, close), the Sunday overnight session and any session
  the user adds. They can be turned off and retimed; only the user's own sessions can be deleted.
- triggered: event (the watcher), forge (after the Warden's hunt), manual (Run trading loop). No time; only their
  buying switch and focus are edited.

A scheduled session:
  {"enabled": true, "at": "open-45" | "close+10" | "13:30", "days": ["Mon", ...], "when": "market open today",
   "entries": false, "focus": "..."}
  at:   "open±N" / "close±N" = minutes from today's NYSE open/close (half days shift with it; needs a market day);
        "HH:MM" = a Mountain clock time.
  days: the weekdays it may run on.
  when: "market open today" | "market open tomorrow" (e.g. Sunday evening before a trading Monday) | "any day".
"""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

MT = ZoneInfo("America/Denver")   # session clock times are Mountain, whatever this computer's time zone

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAYS = DAYS[:5]
WHEN = ["market open today", "market open tomorrow", "any day"]
BUILTIN = ("premarket", "open", "preclose", "close", "overnight")    # retimed / turned off, never deleted
TRIGGERED = ("event", "forge", "manual")                            # no time of their own
RESERVED = set(BUILTIN) | set(TRIGGERED) | {"chat", "warden", "hunt", "web", "scheduler", "replan", "vtrail",
                                            "watcher", "tunnel", "fox"}
NAME_RE = re.compile(r"^[a-z][a-z0-9]{1,19}$")
AT_RE = re.compile(r"^(?:(open|close)\s*([+-])\s*(\d{1,3})|(\d{1,2}):(\d{2}))$")

# the old fixed descriptions (time_mt) and what they become
DEFAULT_AT = {"premarket": "open-45", "open": "open+10", "preclose": "close-30", "close": "close+10",
              "overnight": "18:15"}
DEFAULT_DAYS = {"overnight": ["Sun"]}
DEFAULT_WHEN = {"overnight": "market open tomorrow"}


def kind(name: str) -> str:
    return "triggered" if name in TRIGGERED else "scheduled"


def normalize(sessions: dict) -> dict:
    """Fill in missing fields (and convert the old descriptive time_mt) without changing anything set."""
    out = {}
    for name, s in (sessions or {}).items():
        if name.startswith("_") or not isinstance(s, dict):
            out[name] = s
            continue
        s = dict(s)
        s.pop("time_mt", None)
        s.setdefault("entries", name in ("preclose", "event", "overnight", "manual"))
        s.setdefault("focus", "")
        if kind(name) == "scheduled":
            s.setdefault("enabled", True)
            s.setdefault("at", DEFAULT_AT.get(name, "12:00"))
            s.setdefault("days", list(DEFAULT_DAYS.get(name, WEEKDAYS)))
            s.setdefault("when", DEFAULT_WHEN.get(name, "market open today"))
        out[name] = s
    return out


def parse_at(at: str):
    """'open-45' -> ('open', -45); '13:30' -> ('clock', (13, 30)). Raises ValueError."""
    m = AT_RE.match(str(at).strip().lower())
    if not m:
        raise ValueError(f"time '{at}': use HH:MM (Mountain), or open±minutes / close±minutes (e.g. open-45, close+10)")
    if m.group(1):
        n = int(m.group(3)) * (1 if m.group(2) == "+" else -1)
        if abs(n) > 600:
            raise ValueError(f"time '{at}': at most 600 minutes from the open/close")
        return m.group(1), n
    h, mi = int(m.group(4)), int(m.group(5))
    if h > 23 or mi > 59:
        raise ValueError(f"time '{at}' is not a clock time")
    return "clock", (h, mi)


def validate(sessions: dict) -> dict:
    """The sessions as saved: normalized and checked. Raises ValueError with a readable reason."""
    out = normalize(sessions)
    for name in list(BUILTIN) + list(TRIGGERED):
        if name not in out:
            raise ValueError(f"the '{name}' session cannot be deleted (turn it off instead)")
    for name, s in out.items():
        if name.startswith("_"):
            continue
        if name not in BUILTIN and name not in TRIGGERED and not NAME_RE.match(name):
            raise ValueError(f"session name '{name}': 2-20 lowercase letters/digits, starting with a letter")
        if not isinstance(s.get("entries"), bool) or not isinstance(s.get("focus"), str):
            raise ValueError(f"session '{name}': buys must be on/off and focus must be text")
        if kind(name) == "triggered":
            continue
        where, _ = parse_at(s["at"])
        s["at"] = str(s["at"]).strip().lower().replace(" ", "")
        if not isinstance(s.get("enabled"), bool):
            raise ValueError(f"session '{name}': enabled must be on/off")
        days = s.get("days")
        if not isinstance(days, list) or not days or any(d not in DAYS for d in days):
            raise ValueError(f"session '{name}': pick at least one day")
        s["days"] = [d for d in DAYS if d in days]
        if s.get("when") not in WHEN:
            raise ValueError(f"session '{name}': runs on must be one of {', '.join(WHEN)}")
        if where != "clock" and s["when"] != "market open today":
            raise ValueError(f"session '{name}': a time from the open/close needs 'market open today'")
    return out


def describe(s: dict) -> str:
    """'45 min before the open, Mon-Fri, market days' — for the pages and the Fox's prompt."""
    try:
        where, v = parse_at(s.get("at", ""))
    except ValueError:
        return "invalid time"
    if where == "clock":
        t = f"{v[0]:02d}:{v[1]:02d} MT"
    else:
        t = (f"{abs(v)} min {'before' if v < 0 else 'after'} the {where}" if v else f"at the {where}")
    days = s.get("days") or []
    d = ("Mon-Fri" if days == WEEKDAYS else "every day" if days == DAYS else ", ".join(days))
    w = {"market open today": "market days only", "market open tomorrow": "only before a market day",
         "any day": "even when the market is closed"}.get(s.get("when"), "")
    return f"{t}, {d}, {w}"


def _utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def plan_day(sessions: dict, day: date, hours_today: dict | None, hours_tomorrow: dict | None, tz=None) -> dict:
    """Pure: {name: local datetime} of the scheduled sessions that run on `day`.
    hours_*: Robinhood's market hours ({is_open, opens_at, closes_at}) for `day` and the next day."""
    open_today = bool(hours_today and hours_today.get("is_open"))
    open_tomorrow = bool(hours_tomorrow and hours_tomorrow.get("is_open"))
    out = {}
    for name, s in normalize(sessions).items():
        if name.startswith("_") or kind(name) != "scheduled" or not s.get("enabled", True):
            continue
        if DAYS[day.weekday()] not in s["days"]:
            continue
        if (s["when"] == "market open today" and not open_today) or \
           (s["when"] == "market open tomorrow" and not open_tomorrow):
            continue
        try:
            where, v = parse_at(s["at"])
        except ValueError:
            continue
        if where == "clock":
            t = datetime(day.year, day.month, day.day, v[0], v[1], tzinfo=MT).astimezone(tz)   # Mountain clock
        else:
            t = (_utc(hours_today["opens_at" if where == "open" else "closes_at"]) + timedelta(minutes=v)).astimezone(tz)
        out[name] = t
    return dict(sorted(out.items(), key=lambda kv: kv[1]))


def runnable(sessions: dict) -> list:
    """Sessions the user may start by hand (Run session now): every one but the forge (its own button)."""
    return [n for n, s in normalize(sessions).items() if not n.startswith("_") and n != "forge"]
