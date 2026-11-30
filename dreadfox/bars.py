"""Local bar archive: Robinhood OHLCV bars in several timeframes, saved every evening, growing forever.

Robinhood only serves short windows for intraday bars to the API (1-min: today; 5/10-min: a week;
30-min: a month; hourly: 3 months; daily: 5 years). Saving them every trading evening builds the deep
history the Warden's backtests need. Bars are regular-session only, left-edge timestamps in UTC.

Timeframes: 1m 5m 10m 30m 1h 1d (1d bars are dated YYYY-MM-DD).
Files: state/bars/<tf>/<SYM>.json = [[ts, open, high, low, close, volume], ...] oldest first.

  .venv/bin/python -m dreadfox.bars collect [SYM ...]     save today's bars (default: universe + holdings)
  .venv/bin/python -m dreadfox.bars coverage [SYM]        how much history each timeframe has
"""
import json
import pickle
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from dreadfox import game

DIR = game.STATE / "bars"
TF = {  # tf: (robinhood interval, span it can fetch, minutes per bar)
    "1m": ("minute", "day", 1), "5m": ("5minute", "week", 5), "10m": ("10minute", "week", 10),
    "30m": ("30minute", "month", 30), "1h": ("hour", "3month", 60), "1d": ("day", "5year", 390),
}
ORDER = ["1m", "5m", "10m", "30m", "1h", "1d"]
URL = "https://api.robinhood.com/quotes/historicals/"


def _headers() -> dict:
    p = Path.home() / ".config" / "rh_individual" / "robinhoodsession.pickle"
    try:
        d = pickle.load(open(p, "rb"))
    except OSError:
        import rh_individual.broker as broker        # no saved session yet: log in (saves one)
        broker.login()
        d = pickle.load(open(p, "rb"))
    return {"Authorization": f"{d['token_type']} {d['access_token']}", "Accept": "application/json"}


def fetch(symbols: list, tf: str, headers: dict | None = None) -> dict:
    """{SYM: [[ts, o, h, l, c, v], ...]} from Robinhood for one timeframe (real bars only)."""
    interval, span, _ = TF[tf]
    headers = headers or _headers()
    out = {}
    for i in range(0, len(symbols), 25):
        chunk = symbols[i:i + 25]
        for attempt in range(3):
            r = requests.get(URL, headers=headers, timeout=30,
                             params={"symbols": ",".join(chunk), "interval": interval, "span": span, "bounds": "regular"})
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            break
        for res in r.json().get("results") or []:
            if not res:
                continue
            rows = []
            for b in res.get("historicals") or []:
                if b.get("interpolated") or not b.get("close_price"):
                    continue
                ts = b["begins_at"][:10] if tf == "1d" else b["begins_at"]
                rows.append([ts, float(b["open_price"]), float(b["high_price"]), float(b["low_price"]),
                             float(b["close_price"]), float(b.get("volume") or 0)])
            out[res["symbol"].upper()] = rows
        time.sleep(0.3)
    return out


def path(tf: str, sym: str) -> Path:
    return DIR / tf / f"{sym.upper()}.json"


def load(sym: str, tf: str) -> list:
    """Archived bars as dicts {date, open, high, low, close, volume} (date = ts), oldest first."""
    try:
        rows = json.loads(path(tf, sym).read_text())
    except (OSError, ValueError):
        return []
    return [{"date": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]} for r in rows]


def merge(tf: str, sym: str, rows: list) -> int:
    """Add new bars to the archive (newer data wins on the same timestamp). Returns bars added."""
    p = path(tf, sym)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = {r[0]: r for r in json.loads(p.read_text())}
    except (OSError, ValueError):
        old = {}
    n = len(old)
    old.update({r[0]: r for r in rows})
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps([old[k] for k in sorted(old)], separators=(",", ":")))
    tmp.replace(p)
    return len(old) - n


def default_symbols() -> list:
    c = game.cfg()
    held = {p["symbol"] for p in (game.sync()["sheet"].get("account") or {}).get("positions", [])}
    uni = {t for t, a in c.get("assets", {}).items() if a.get("enabled", True) and not a.get("unknown")}
    return sorted(held | uni)


def collect(symbols: list | None = None, tfs: list | None = None) -> dict:
    """Save every timeframe's current window into the archive. {tf: bars added}."""
    symbols = [s.upper() for s in (symbols or default_symbols())]
    h = _headers()
    added = {}
    for tf in tfs or ORDER:
        try:
            got = fetch(symbols, tf, h)
        except requests.RequestException as e:
            added[tf] = f"error: {e}"
            continue
        added[tf] = sum(merge(tf, s, rows) for s, rows in got.items())
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "last_collect.json").write_text(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                       "added": added, "symbols": len(symbols)}))
    return added


def sessions(bars: list) -> int:
    """Number of distinct trading days in a bar list."""
    return len({b["date"][:10] for b in bars})


def coverage(sym: str) -> dict:
    """{tf: {"bars": n, "days": trading days, "from": first, "to": last}}"""
    out = {}
    for tf in ORDER:
        b = load(sym, tf)
        out[tf] = {"bars": len(b), "days": sessions(b), "from": b[0]["date"] if b else None,
                   "to": b[-1]["date"] if b else None}
    return out


def main(argv):
    if argv[:1] == ["collect"]:
        print(json.dumps(collect(argv[1:] or None)))
    elif argv[:1] == ["coverage"]:
        syms = argv[1:] or default_symbols()[:5]
        for s in syms:
            cv = coverage(s)
            print(s, " ".join(f"{tf}:{v['days']}d/{v['bars']}b" for tf, v in cv.items()))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
