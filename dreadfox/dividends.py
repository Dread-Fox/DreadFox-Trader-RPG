"""Tide Harvest: dividend capture on income ETFs.

Robinhood's fundamentals give each fund its latest declared `ex_dividend_date`, `dividend_per_share` and
`distribution_frequency`; nothing (robin_stocks or the Robinhood MCP) lists an ex-date before the fund declares it.
So when the listed ex-date has already passed, the next one is *estimated* and marked so:

  * every ex-date ever seen is kept in the cache's history (seeded from the account's own dividend records,
    which hold real past ex-dates for anything ever owned), so the estimate can copy the pattern of the same
    month a year earlier (e.g. SCHD: 4th Wednesday of March), and
  * otherwise it keeps the last ex-date's weekday pattern (2nd Thursday stays 2nd Thursday), stepped by the
    frequency (Robinhood's, or assets.<SYM>.dividend_frequency in config.json when set; or inferred from history).

The declared amount comes from the account's dividend record for that ex-date when there is one (the fundamentals'
dividend_per_share can lag a quarter).

To receive a dividend you must own the shares before the ex-date, so the buy window is the
last N trading days *before* it (weekdays; market holidays are not subtracted, so the window
can be a day early around holidays). A buy window never opens on an estimated date: it waits for the declaration.

Online: a script spell (dreadfox/spell_scripts.py) can look ex-dates up from any outside source and publish them as
the shared fact dividend:<SYM> (dreadfox/facts.py). A date it reports as declared counts as declared (and opens the
buy window) when it is sooner than anything Robinhood lists; its past ex-dates feed the estimates.

Every ticker in the universe is fetched (not only income ETFs), so the Sectors page can show each one's next
ex-dividend date (upcoming(): cache only; refreshed by the daily scheduler, the Fox's plan, and in the background
when the pages find the cache stale).

  python -m dreadfox.dividends            refresh and show the calendar
  python -m dreadfox.dividends all        refresh every ticker and show each next ex-date
"""
import json
import sys
import threading
import time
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


MONTHS = {"monthly": 1, "quarterly": 3, "semi-annual": 6, "semiannual": 6, "annual": 12}
FREQ_NAMES = {1: "Monthly", 3: "Quarterly", 6: "Semi-annual", 12: "Annual"}


def _nth(d: date) -> int:
    return (d.day - 1) // 7 + 1


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th <weekday> of the month; the last one when the month has fewer than n."""
    first = date(year, month, 1)
    d = first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    while d.month != month:
        d -= timedelta(days=7)
    return d


def _dates(listed, history) -> list:
    out = set()
    for x in list(history or []) + [listed]:
        if x:
            try:
                out.add(date.fromisoformat(str(x)[:10]))
            except ValueError:
                pass
    return sorted(out)


def infer_months(history) -> int | None:
    """Months between payouts, from the median gap of known ex-dates (None with fewer than 2)."""
    ds = _dates(None, history)
    gaps = sorted((b - a).days for a, b in zip(ds, ds[1:]) if (b - a).days > 10)
    if not gaps:
        return None
    g = gaps[len(gaps) // 2]
    return min(MONTHS.values(), key=lambda m: abs(m * 30.4 - g))


def next_ex_date(listed: str | None, frequency: str | None, today: date, history=None) -> dict:
    """The next ex-dividend date on or after today: a declared one if any is still ahead, else an estimate
    (with its basis) from the same month in an earlier year, or the last ex-date's weekday pattern."""
    ds = _dates(listed, history)
    if not ds:
        return {"ex_date": None, "estimated": False}
    ahead = [d for d in ds if d >= today]
    if ahead:
        return {"ex_date": ahead[0].isoformat(), "estimated": False}
    last = ds[-1]
    months = MONTHS.get((frequency or "").strip().lower()) or infer_months(ds)
    if not months:
        return {"ex_date": None, "estimated": False, "last_ex_date": last.isoformat()}
    y, m = last.year, last.month
    for _ in range(40):
        m += months
        y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
        same = [d for d in ds if d.month == m and d.year < y]
        ref = same[-1] if same else last
        cand = _nth_weekday(y, m, ref.weekday(), _nth(ref))
        if cand > last and cand >= today:
            basis = (f"same week as {ref:%b} {ref.day}, {ref.year}" if same
                     else f"pattern of the last ex-date ({last:%b} {last.day})")
            return {"ex_date": cand.isoformat(), "estimated": True, "last_ex_date": last.isoformat(), "basis": basis}
    return {"ex_date": None, "estimated": False, "last_ex_date": last.isoformat()}


def frequency(sym: str, f: dict | None, c: dict | None = None, history=None) -> str | None:
    """assets.<SYM>.dividend_frequency (config override) > Robinhood's > inferred from known ex-dates."""
    o = ((c or {}).get("assets", {}).get(sym) or {}).get("dividend_frequency")
    if o:
        return o
    if f and f.get("distribution_frequency"):
        return f["distribution_frequency"]
    n = infer_months(history)
    return FREQ_NAMES.get(n) if n else None


def date_status(nx: dict) -> str:
    if not nx.get("ex_date"):
        return "unknown"
    if nx.get("estimated"):
        return (f"ESTIMATED ({nx.get('basis')}); the fund has not declared it yet, so it is a guess, not a fact; "
                f"no buy window opens until Robinhood lists the declared date")
    return f"declared by the fund ({nx.get('source') or 'Robinhood'})"


def web_fact(sym: str) -> dict | None:
    """What a script spell found online for sym (shared fact dividend:<SYM>, dreadfox/facts.py):
    {"ex_date": "YYYY-MM-DD", "declared": bool, "amount"?: float, "history"?: [past ex-dates], "source"?: "..."}.
    None when no spell publishes it or it expired."""
    try:
        from dreadfox import facts
        row = facts.get_row(f"dividend:{sym}")
    except Exception:
        return None
    if not row or not isinstance(row.get("value"), dict):
        return None
    return {**row["value"], "_spell": row.get("source")}


def lookup(cal: dict, sym: str, today: date, c: dict | None = None) -> dict:
    """Next ex-date for sym: {ex_date, estimated, basis?, last_ex_date?, frequency, date_status, source?, amount?}.
    Robinhood's declared date first; a date a script spell looked up online (dividend:<SYM>) and found DECLARED
    counts as declared too (Robinhood often lists a new ex-date days after the fund announces it); its past
    ex-dates sharpen the estimate when nothing is declared."""
    f = cal.get("funds", {}).get(sym) or {}
    hist = list(cal.get("history", {}).get(sym, []))
    web = web_fact(sym)
    for d in (web or {}).get("history") or []:
        if isinstance(d, str) and d[:10] not in hist:
            hist.append(d[:10])
    fq = frequency(sym, f, c, hist)
    nx = next_ex_date(f.get("ex_dividend_date"), fq, today, sorted(hist))
    if nx.get("ex_date") and not nx.get("estimated"):
        nx["source"] = "Robinhood"
    wx = (web or {}).get("ex_date")
    try:
        wd = date.fromisoformat(str(wx)[:10]) if wx else None
    except ValueError:
        wd = None
    if web and wd and wd >= today and web.get("declared"):
        rh_d = date.fromisoformat(nx["ex_date"]) if nx.get("ex_date") and not nx.get("estimated") else None
        if rh_d is None or wd < rh_d:                   # declared online and sooner than anything Robinhood declared
            src = f"{web.get('source') or 'online'} (spell {web.get('_spell')})"
            nx = {"ex_date": wd.isoformat(), "estimated": False, "source": src,
                  **({"last_ex_date": nx["last_ex_date"]} if nx.get("last_ex_date") else {})}
            if web.get("amount") is not None:
                try:
                    nx["amount"] = float(web["amount"])
                except (TypeError, ValueError):
                    pass
    return {**nx, "frequency": fq, "date_status": date_status(nx)}


def trading_days_between(a: date, b: date) -> int:
    """Weekdays strictly after a up to and including b (0 if b <= a)."""
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def window(ex_date: str | None, today: date, n: int, estimated: bool = False) -> dict:
    """Buy window = the last n trading days before the ex-date (today must be before it). An estimated ex-date
    never opens it (awaiting_declaration says it would have)."""
    if not ex_date:
        return {"in_window": False, "days_to_ex": None}
    ex = date.fromisoformat(ex_date)
    days = trading_days_between(today, ex)          # 1 = ex-date is the next trading day: last chance
    inside = today < ex and 1 <= days <= n
    out = {"in_window": inside and not estimated, "days_to_ex": days}
    if inside and estimated:
        out["awaiting_declaration"] = True
    return out


def _account_dividends(rh, cal: dict) -> list:
    """[(symbol, ex_date, rate)] from the account's dividend records (real past ex-dates for anything owned).
    Instrument URL -> symbol lookups are cached in cal["instruments"]."""
    get = getattr(rh, "get_dividends", None)
    if not get:
        return []
    try:
        recs = get() or []
    except Exception:
        return []
    inst = cal.setdefault("instruments", {})
    out = []
    for d in recs:
        url, ex = d.get("instrument"), (d.get("ex_dividend_date") or "")[:10]
        if not url or not ex or d.get("state") in ("voided",):
            continue
        if url not in inst:
            try:
                inst[url] = (rh.get_symbol_by_url(url) or "").upper()
            except Exception:
                continue
        if inst[url]:
            out.append((inst[url], ex, d.get("rate")))
    return out


def refresh(symbols: list, rh=None) -> dict:
    if rh is None:
        import rh_individual.broker as broker
        broker.login()
        rh = broker.rh
    old = json.loads(CAL.read_text()) if CAL.exists() else {}
    cal = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "funds": dict(old.get("funds", {})), "history": old.get("history", {}),
           "instruments": old.get("instruments", {})}
    for i in range(0, len(symbols), 20):
        for f in rh.get_fundamentals(symbols[i:i + 20]) or []:
            if f and f.get("symbol"):
                cal["funds"][f["symbol"].upper()] = {k: f.get(k) for k in (
                    "ex_dividend_date", "dividend_per_share", "distribution_frequency", "payable_date",
                    "record_date", "dividend_yield")}
    hist = cal["history"]
    for sym, f in cal["funds"].items():
        ex = (f or {}).get("ex_dividend_date")
        if ex:
            hist.setdefault(sym, [])
            if ex[:10] not in hist[sym]:
                hist[sym].append(ex[:10])
    for sym, ex, rate in _account_dividends(rh, cal):
        hist.setdefault(sym, [])
        if ex not in hist[sym]:
            hist[sym].append(ex)
        f = cal["funds"].get(sym)
        if f and rate and (f.get("ex_dividend_date") or "")[:10] == ex:
            f["dividend_per_share"], f["amount_source"] = rate, "declared (account dividend record)"
    for sym in hist:
        hist[sym].sort()
    game.STATE.mkdir(exist_ok=True)
    CAL.write_text(json.dumps(cal, indent=2))
    return cal


def load(symbols: list, max_age_hours: float = 20, rh=None, c: dict | None = None) -> dict:
    """Cached calendar; refreshed from Robinhood when older than max_age_hours or missing symbols. A refresh
    always covers the whole universe (and everything cached), so the Sectors page never loses tickers."""
    cal = json.loads(CAL.read_text()) if CAL.exists() else {}
    fresh = cal.get("ts") and datetime.now(timezone.utc) - datetime.fromisoformat(cal["ts"]) < \
        timedelta(hours=max_age_hours)
    if not fresh or any(s not in cal.get("funds", {}) for s in symbols):
        try:
            everyone = set(universe(c)) if c is not None else set()
            cal = refresh(sorted(set(symbols) | everyone | set(cal.get("funds", {}))), rh)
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
    cal = load(syms, rh=rh, c=c)
    out = {}
    for s in syms:
        f = cal.get("funds", {}).get(s)
        if not f and not web_fact(s):
            out[s] = {"ex_date": None, "reason": "no dividend data"}
            continue
        f = f or {}
        nx = lookup(cal, s, today, c)
        w = window(nx["ex_date"], today, dc.get("buy_window_trading_days", 3), nx.get("estimated", False))
        dps = float(nx.get("amount") or f.get("dividend_per_share") or 0)
        px = prices.get(s)
        out[s] = {**nx, **w, "dividend_per_share": dps,
                  "capture_yield_pct": round(dps / px * 100, 3) if px else None}
    return out


def universe(c: dict) -> list:
    return sorted(t for t in c.get("assets", {}))


def is_stale(c: dict, max_age_hours: float = 20) -> bool:
    cal = json.loads(CAL.read_text()) if CAL.exists() else {}
    if not cal.get("ts"):
        return True
    old = datetime.now(timezone.utc) - datetime.fromisoformat(cal["ts"]) >= timedelta(hours=max_age_hours)
    return old or any(s not in cal.get("funds", {}) for s in universe(c))


def refresh_all(c: dict | None = None, rh=None) -> dict:
    """Fetch every universe ticker (plus anything already cached) from Robinhood, then set each ticker's
    "pays a dividend" flag from what came back."""
    c = c or game.cfg()
    cal = json.loads(CAL.read_text()) if CAL.exists() else {}
    cal = refresh(sorted(set(universe(c)) | set(cal.get("funds", {}))), rh)
    sync_flags(cal)
    return cal


def pays(f: dict | None, today: date | None = None):
    """Does it pay a dividend now? Yes when its last ex-date is within ~13 months (an annual payer counts) or ahead;
    Robinhood keeps long-stopped dividends (e.g. a 2012 payout), which do not count. None = no data (left as is)."""
    if not f:
        return None
    ex = f.get("ex_dividend_date")
    if not ex:
        return False
    return date.fromisoformat(ex[:10]) >= (today or date.today()) - timedelta(days=400)


_cfg_lock = threading.Lock()


def sync_flags(cal: dict | None = None) -> list:
    """assets.<SYM>.dividend follows Robinhood's dividend data (Control -> Sectors shows it, read-only).
    Returns [(sym, new value)] for the flags it changed; config.json is written only when something changed."""
    cal = cal if cal is not None else (json.loads(CAL.read_text()) if CAL.exists() else {})
    with _cfg_lock:
        c = game.cfg()
        changed = []
        for sym, a in c.get("assets", {}).items():
            p = pays(cal.get("funds", {}).get(sym))
            if p is not None and bool(a.get("dividend")) != p:
                a["dividend"] = p
                changed.append((sym, p))
        if changed:
            game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
            with (game.STATE / "config_changes.jsonl").open("a") as fh:
                fh.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                     "by": "dividend data", "via": "dividends.sync_flags",
                                     "changes": {f"assets.{s}.dividend": v for s, v in changed}}) + "\n")
    return changed


_bg = {"t": 0.0, "lock": threading.Lock()}


def refresh_in_background(c: dict, every_s: float = 600) -> bool:
    """For the pages: refresh a stale cache off the window/request thread (at most once per every_s)."""
    if not is_stale(c) or time.time() - _bg["t"] < every_s or not _bg["lock"].acquire(blocking=False):
        return False
    _bg["t"] = time.time()

    def work():
        try:
            refresh_all(c)
        except Exception:
            pass
        finally:
            _bg["lock"].release()
    threading.Thread(target=work, daemon=True).start()
    return True


def upcoming(c: dict, today: date | None = None) -> dict:
    """Cache only (never calls Robinhood): {sym: {ex_date, estimated, days_to_ex, dividend_per_share, frequency,
    label}} for every universe ticker Robinhood gave a dividend for."""
    today = today or date.today()
    cal = json.loads(CAL.read_text()) if CAL.exists() else {}
    out = {}
    for s in universe(c):
        f = cal.get("funds", {}).get(s)
        if not pays(f, today) and not web_fact(s):     # none, or a dividend stopped years ago
            continue
        nx = lookup(cal, s, today, c)
        if not nx.get("ex_date"):
            continue
        ex = date.fromisoformat(nx["ex_date"])
        days = trading_days_between(today, ex)
        dps = float(nx.get("amount") or (f or {}).get("dividend_per_share") or 0)
        amt = (f"${dps:.2f}" if dps >= 0.1 else f"${dps:.4f}".rstrip("0")) if dps else ""
        label = (f"ex-div {ex:%b} {ex.day}" + (" (est., not declared)" if nx["estimated"] else "")
                 + (" · today" if ex == today else f" · in {days} trading day{'s' if days != 1 else ''}")
                 + (f" · {amt}/sh" if amt else ""))
        out[s] = {**nx, "days_to_ex": days, "dividend_per_share": dps, "label": label}
    return out


def main(argv):
    c = game.cfg()
    if argv[:1] == ["all"]:
        refresh_all(c)
        for s_, r in sorted(upcoming(c).items(), key=lambda x: x[1]["ex_date"]):
            print(f"{s_:5} {r['label']}  ({r.get('frequency') or '?'})")
        return 0
    prices = json.loads((game.STATE / "prices.json").read_text()) if (game.STATE / "prices.json").exists() else {}
    refresh_all(c)                                   # force a refresh (keeps the ex-date history)
    for s, r in sorted(calendar(c, prices).items(), key=lambda x: x[1].get("ex_date") or "9"):
        print(f"{s:5} ex {r.get('ex_date')}{' (est.)' if r.get('estimated') else '       '} "
              f"in {r.get('days_to_ex')} trading days  ${r.get('dividend_per_share', 0):.4f}/sh "
              f"{'' if r.get('capture_yield_pct') is None else str(r['capture_yield_pct']) + '%'}"
              f"{'  ← BUY WINDOW' if r.get('in_window') else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
