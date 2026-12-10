"""Local bar archive: Robinhood OHLCV bars in several timeframes, saved every evening, growing forever.

Robinhood only serves short windows for intraday bars to the API (1-min: today; 5/10-min: a week;
30-min: a month; hourly: 3 months; daily: 5 years). Saving them every trading evening builds the deep
history the Warden's backtests need. Left-edge timestamps in UTC.

Two archives:
  state/bars/<tf>/<SYM>.json        regular session only (9:30-16:00 ET)
  state/bars/ext/<tf>/<SYM>.json    around the clock (Robinhood bounds 24_5: pre-market, regular, after-hours and the
                                    overnight 24 Hour Market), intraday timeframes only; it also reaches further back
A strategy reads one or the other: its recipe's "session" ("24h", or regular when absent). With
warden.study.extended_hours_indicators on (the default), the hunt and the lab breed and test both versions and keep
the better. A 24h strategy computes its indicators on the around-the-clock bars but only trades where orders can
really happen: a decision is taken only at a bar that ENDS
during regular hours (fills at the next bar's open), and stops / targets / trailing stops only trigger on bars that
overlap the regular session. Each loaded bar carries "rth" (overlaps 9:30-16:00 ET) and "judge" (ends in [9:30, 16:00) ET).

Timeframes: 1m 5m 10m 30m 1h 1d (1d bars are dated YYYY-MM-DD).
Files: state/bars/<tf>/<SYM>.json = [[ts, open, high, low, close, volume], ...] oldest first.

  .venv/bin/python -m dreadfox.bars collect [SYM ...]     save today's bars (default: universe + holdings)
  .venv/bin/python -m dreadfox.bars coverage [SYM]        how much history each timeframe has

Any other ticker is fetched on demand the first time something studies it (ensure(), via backtest.data_for).
"""
import json
import pickle
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from zoneinfo import ZoneInfo

import requests

from dreadfox import game

DIR = game.STATE / "bars"
EXT_DIR = DIR / "ext"
ET = ZoneInfo("America/New_York")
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


def ext_on() -> bool:
    """Also breed and test strategies whose indicators read around-the-clock bars (a recipe's "session": "24h";
    warden.study.extended_hours_indicators, default on). Each strategy keeps the session it was proven on."""
    return bool(game.cfg().get("warden", {}).get("study", {}).get("extended_hours_indicators", True))


TRADABILITY = game.STATE / "tradability.json"         # {SYM: {"all_day": bool, "day": "YYYY-MM-DD"}} (broker)


def all_day(sym: str) -> bool:
    """Does the ticker trade in Robinhood's overnight 24 Hour Market? Robinhood's answer saved by the broker
    (rh_individual.broker.all_day_tradable); without one, whether the around-the-clock archive has overnight bars."""
    try:
        v = json.loads(TRADABILITY.read_text()).get(sym.upper())
        if v is not None:
            return bool(v.get("all_day"))
    except (OSError, ValueError):
        pass
    from dreadfox import recipes
    rows = load(sym, "5m", ext=True)[-2000:] or load(sym, "1h", ext=True)[-300:]
    return sum(1 for b in rows if recipes.phase_of(b["date"]) == "overnight") >= 10


def flags(ts: str, tf: str) -> tuple[bool, bool]:
    """(rth, judge) for one intraday bar starting at ts (UTC): rth = it overlaps the regular session 9:30-16:00 ET
    on a weekday; judge = it ENDS in [9:30, 16:00) ET, so a decision taken at its close can be acted on at once."""
    a = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(ET)
    if a.weekday() >= 5:
        return False, False
    mins = TF[tf][2]
    start = a.hour * 60 + a.minute
    end = start + mins
    return (end > 570 and start < 960), (570 <= end < 960)


def _dicts(rows: list, tf: str, ext: bool) -> list:
    out = []
    for r in rows:
        b = {"date": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]}
        if ext and tf != "1d":
            b["rth"], b["judge"] = flags(r[0], tf)
        out.append(b)
    return out


def fetch(symbols: list, tf: str, headers: dict | None = None, bounds: str = "regular") -> dict:
    """{SYM: [[ts, o, h, l, c, v], ...]} from Robinhood for one timeframe (real bars only). bounds: "regular" or
    "24_5" (around the clock)."""
    interval, span, _ = TF[tf]
    headers = headers or _headers()
    out = {}
    for i in range(0, len(symbols), 25):
        chunk = symbols[i:i + 25]
        for attempt in range(3):
            r = requests.get(URL, headers=headers, timeout=30,
                             params={"symbols": ",".join(chunk), "interval": interval, "span": span, "bounds": bounds})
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


def path(tf: str, sym: str, ext: bool = False) -> Path:
    return (EXT_DIR if ext else DIR) / tf / f"{sym.upper()}.json"


def _rows(p: Path) -> list:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return []


def load(sym: str, tf: str, ext: bool = False) -> list:
    """Archived bars as dicts {date, open, high, low, close, volume} (date = ts), oldest first. ext: intraday
    timeframes come from the around-the-clock archive, with any older regular-session bars from before it began in
    front, and carry the rth / judge flags."""
    if not ext or tf == "1d":
        return _dicts(_rows(path(tf, sym)), tf, False)
    e = _rows(path(tf, sym, True))
    if not e:                                          # no around-the-clock bars yet: the regular ones
        return _dicts(_rows(path(tf, sym)), tf, False)
    older = [r for r in _rows(path(tf, sym)) if r[0] < e[0][0]]
    return _dicts(older + e, tf, True)


def with_flags(rows: list, tf: str) -> list:
    """Freshly fetched around-the-clock rows as flagged dicts (for the item watcher)."""
    return _dicts(rows, tf, True)


def merge(tf: str, sym: str, rows: list, ext: bool = False) -> int:
    """Add new bars to the archive (newer data wins on the same timestamp). Returns bars added."""
    p = path(tf, sym, ext)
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


def collect(symbols: list | None = None, tfs: list | None = None, mark: bool = True) -> dict:
    """Save every timeframe's current window into the archive. {tf: bars added}. mark=False for a partial fetch
    (a few new tickers): it must not stamp last_collect.json, which tells the hunt the whole universe is fresh."""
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
        if tf != "1d":                                  # the around-the-clock archive (indicators)
            try:
                got = fetch(symbols, tf, h, bounds="24_5")
                added[f"{tf} 24h"] = sum(merge(tf, s, rows, ext=True) for s, rows in got.items())
            except requests.RequestException as e:
                added[f"{tf} 24h"] = f"error: {e}"
    DIR.mkdir(parents=True, exist_ok=True)
    if not mark:
        return added
    (DIR / "last_collect.json").write_text(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                       "added": added, "symbols": len(symbols)}))
    return added


_tried: dict = {}                                    # {SYM: time of the last on-demand fetch} (this process)
RETRY_S = 3600
AUTO_FETCH = True                                    # tests turn it off (conftest)


def ensure(sym: str) -> bool:
    """Any ticker can be studied: one with no daily bars in the archive (never collected: not in the universe, or
    switched off) has its whole Robinhood window fetched now (5 years of daily bars, 3 months hourly, ...).
    At most one try per ticker an hour, so an unknown symbol doesn't refetch on every call. True if it fetched."""
    sym = sym.upper()
    if not AUTO_FETCH or not sym or _rows(path("1d", sym)) or time.time() - _tried.get(sym, 0) < RETRY_S:
        return False
    _tried[sym] = time.time()
    try:
        added = collect([sym], mark=False)
    except Exception as e:
        print(f"bars: could not fetch {sym} ({type(e).__name__}: {e})", file=sys.stderr)
        return False
    return bool(_rows(path("1d", sym))) or any(isinstance(v, int) and v for v in added.values())


def sessions(bars: list) -> int:
    """Number of distinct trading days in a bar list (regular-session bars only when the bars are flagged)."""
    return len({b["date"][:10] for b in bars if b.get("rth", True)})


def coverage(sym: str) -> dict:
    """{tf: {"bars": n, "days": trading days, "from": first, "to": last}}"""
    out = {}
    for tf in ORDER:
        b = load(sym, tf)
        out[tf] = {"bars": len(b), "days": sessions(b), "from": b[0]["date"] if b else None,
                   "to": b[-1]["date"] if b else None}
        if tf != "1d" and (e := load(sym, tf, ext=True)) and e[-1].get("rth") is not None:
            out[f"{tf} 24h"] = {"bars": len(e), "days": sessions(e), "from": e[0]["date"], "to": e[-1]["date"]}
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
