"""Tide Harvest: dividend capture on income ETFs.

Robinhood's fundamentals give each fund its `ex_dividend_date`, `dividend_per_share` and
`distribution_frequency`. The listed ex-date is sometimes the one that just passed; then the
next one is estimated from the frequency (monthly ~1 month, quarterly ~3 months later) and
marked "estimated".

To receive a dividend you must own the shares before the ex-date, so the buy window is the
last N trading days *before* it (weekdays; market holidays are not subtracted, so the window
can be a day early around holidays).

  python -m dreadfox.dividends            refresh and show the calendar
"""
import json
import sys
from datetime import date, datetime, timedelta, timezone

from dreadfox import game

CAL = game.STATE / "dividends.json"
STEP_DAYS = {"monthly": 30, "quarterly": 91, "semi-annual": 182, "semiannual": 182, "annual": 365}


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return date(y, m, 28)


def next_ex_date(listed: str | None, frequency: str | None, today: date) -> dict:
    """The next ex-dividend date on or after today: listed if still ahead, else estimated."""
    if not listed:
        return {"ex_date": None, "estimated": False}
    d = date.fromisoformat(listed[:10])
    if d >= today:
        return {"ex_date": d.isoformat(), "estimated": False}
    f = (frequency or "").strip().lower()
    months = {"monthly": 1, "quarterly": 3, "semi-annual": 6, "semiannual": 6, "annual": 12}.get(f)
    if not months:
        return {"ex_date": None, "estimated": False, "last_ex_date": d.isoformat()}
    while d < today:
        d = _add_months(d, months)
    return {"ex_date": d.isoformat(), "estimated": True, "last_ex_date": listed[:10]}


def trading_days_between(a: date, b: date) -> int:
    """Weekdays strictly after a up to and including b (0 if b <= a)."""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def window(ex_date: str | None, today: date, n: int) -> dict:
    """Buy window = the last n trading days before the ex-date (today must be before it)."""
    if not ex_date:
        return {"in_window": False, "days_to_ex": None}
    ex = date.fromisoformat(ex_date)
    days = trading_days_between(today, ex)          # 1 = ex-date is the next trading day: last chance
    return {"in_window": today < ex and 1 <= days <= n, "days_to_ex": days}


def refresh(symbols: list, rh=None) -> dict:
    if rh is None:
        import rh_individual.broker as broker
        broker.login()
        rh = broker.rh
    cal = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "funds": {}}
    for i in range(0, len(symbols), 20):
        for f in rh.get_fundamentals(symbols[i:i + 20]) or []:
            if f and f.get("symbol"):
                cal["funds"][f["symbol"].upper()] = {k: f.get(k) for k in (
                    "ex_dividend_date", "dividend_per_share", "distribution_frequency", "payable_date",
                    "dividend_yield")}
    game.STATE.mkdir(exist_ok=True)
    CAL.write_text(json.dumps(cal, indent=2))
    return cal


def load(symbols: list, max_age_hours: float = 20, rh=None) -> dict:
    """Cached calendar; refreshed from Robinhood when older than max_age_hours or missing symbols."""
    cal = json.loads(CAL.read_text()) if CAL.exists() else {}
    fresh = cal.get("ts") and datetime.now(timezone.utc) - datetime.fromisoformat(cal["ts"]) < \
        timedelta(hours=max_age_hours)
    if not fresh or any(s not in cal.get("funds", {}) for s in symbols):
        try:
            cal = refresh(sorted(set(symbols) | set(cal.get("funds", {}))), rh)
        except Exception as e:                       # offline: use what we have, say so
            cal.setdefault("funds", {})
            cal["error"] = f"{type(e).__name__}: {e}"
    return cal


def calendar(c: dict, prices: dict, today: date | None = None, rh=None) -> dict:
    """{sym: {ex_date, estimated, days_to_ex, in_window, dividend_per_share, capture_yield_pct}}"""
    today = today or date.today()
    dc = c.get("dividend_capture", {})
    types = set(dc.get("item_types", ["income_etf"]))
    syms = sorted(t for t, a in c.get("assets", {}).items() if a.get("item_type") in types and a.get("enabled", True))
    cal = load(syms, rh=rh)
    out = {}
    for s in syms:
        f = cal.get("funds", {}).get(s)
        if not f:
            out[s] = {"ex_date": None, "reason": "no dividend data"}
            continue
        nx = next_ex_date(f.get("ex_dividend_date"), f.get("distribution_frequency"), today)
        w = window(nx["ex_date"], today, dc.get("buy_window_trading_days", 3))
        dps = float(f.get("dividend_per_share") or 0)
        px = prices.get(s)
        out[s] = {**nx, **w, "frequency": f.get("distribution_frequency"), "dividend_per_share": dps,
                  "capture_yield_pct": round(dps / px * 100, 3) if px else None}
    return out


def main(argv):
    c = game.cfg()
    prices = json.loads((game.STATE / "prices.json").read_text()) if (game.STATE / "prices.json").exists() else {}
    if CAL.exists():
        CAL.unlink()                                 # force a refresh
    for s, r in sorted(calendar(c, prices).items(), key=lambda x: x[1].get("ex_date") or "9"):
        print(f"{s:5} ex {r.get('ex_date')}{' (est.)' if r.get('estimated') else '       '} "
              f"in {r.get('days_to_ex')} trading days  ${r.get('dividend_per_share', 0):.4f}/sh "
              f"{'' if r.get('capture_yield_pct') is None else str(r['capture_yield_pct']) + '%'}"
              f"{'  ← BUY WINDOW' if r.get('in_window') else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
