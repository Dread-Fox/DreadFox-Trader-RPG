"""Order module for the individual Robinhood account, via robin_stocks.

Every write goes through _guard(): kill switch, ticker allowlist, wards, slot
weights (no per-order dollar cap), open-position cap, and a pinned account number. With "live": false
in limits.json (the default) orders are journaled, never sent.

Credentials come from the environment only, never from files in this repo:
  RH_USERNAME, RH_PASSWORD, and optionally RH_TOTP_SECRET (authenticator seed).
"""
import contextlib
import contextvars
import json
import os
import sys
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import robin_stocks.robinhood as rh

HERE = Path(__file__).resolve().parent
LIMITS_FILE = HERE / "limits.json"
JOURNAL = HERE / "journal.jsonl"
KILL_SWITCH = HERE / "KILL"
SESSION_DIR = Path.home() / ".config" / "rh_individual"
CREDENTIALS = SESSION_DIR / "credentials.env"     # KEY=value lines, chmod 600, filled in by the user
FOX_JOURNAL = HERE.parent / "dreadfox" / "journal.jsonl"


class GuardError(Exception):
    pass


class OrderRejected(GuardError):
    """Robinhood answered an order with no order id: nothing was placed. `max_qty`: the whole shares it said it
    would take ("You can only purchase N shares ... maintenance excess"), else None."""
    def __init__(self, msg: str, max_qty: int | None = None):
        super().__init__(msg)
        self.max_qty = max_qty


def max_qty_from_refusal(detail: str | None) -> int | None:
    """'You can only purchase 18 shares of SQQQ with your available maintenance excess.' -> 18."""
    m = re.search(r"only purchase (\d+) shares?", str(detail or ""))
    return int(m.group(1)) if m else None


def margin_buy_qty(symbol: str, px: float, reserve_pct: float = 0.0, slack_pct: float = 2.0) -> tuple:
    """Whole shares of `symbol` the account's live maintenance excess can carry: Robinhood refuses a margin buy of
    V unless excess >= ratio x V, and the ratio is per stock (25% for most, 90% for SQQQ, 100% for some), so the
    same dollars buy far fewer shares of a high-requirement ticker. reserve_pct % of equity is kept as cushion
    (the Brink Ward's block_pct when it is on); slack_pct covers the price moving before the fill.
    (shares, words) or (None, why) when Robinhood can't be read (the order then goes as sized)."""
    try:
        login()
        port = rh.load_portfolio_profile(account_number=limits()["account_number"]) or {}
        excess = float(port["excess_maintenance_with_uncleared_deposits"])
        equity = float(port.get("equity") or 0)
        from dreadfox import wards
        ratio = float(wards.maintenance_ratios(rh, [symbol.upper()]).get(symbol.upper(), 1.0))
    except Exception as e:
        return None, f"margin room unreadable ({type(e).__name__})"
    room = excess - reserve_pct / 100 * equity
    per = max(ratio, 0.05) * px * (1 + slack_pct / 100)
    n = max(0, int(room // per)) if per > 0 else 0
    return n, (f"maintenance excess ${excess:,.0f}" + (f" less a {reserve_pct:g}% cushion" if reserve_pct else "")
               + f" carries {n} share(s) at {symbol.upper()}'s {ratio:.0%} maintenance requirement")


GAME_LIMITS = HERE.parent / "dreadfox" / "state" / "limits.json"


def limits() -> dict:
    """Broker settings (account, live, sell_scope) overlaid with the Fox's level limits
    (allowlist, position cap, order size, trading_allowed) from the game engine."""
    lim = json.loads(LIMITS_FILE.read_text())
    from rh_individual.local_settings import get as local
    lim["account_number"] = local("trading_account")          # private: from local.json
    if GAME_LIMITS.exists():
        g = json.loads(GAME_LIMITS.read_text())
        for k in ("allowlist", "max_dollars_per_order", "trading_allowed", "slots", "asset_slots", "iron_purse"):
            if k in g:
                lim[k] = g[k]
    return lim


def journal(event: str, **data) -> None:
    rec = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, **data}
    try:                                        # the skills that shaped the order: "[skills: SK-1a2b3]" in its reason
        from dreadfox import skills
        ids = skills.tags(str(data.get("reason", "")))
        if ids:
            rec["skills"] = ids
    except Exception:
        pass
    with JOURNAL.open("a") as f:
        f.write(json.dumps(rec) + "\n")


# ---------- session ----------

_logged_in = False


def _load_credentials() -> None:
    """Fill RH_* env vars from the user's private credentials file if not already set."""
    if not CREDENTIALS.exists():
        return
    if CREDENTIALS.stat().st_mode & 0o077:
        raise GuardError(f"{CREDENTIALS} must be readable only by you: chmod 600 it")
    for line in CREDENTIALS.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if k.strip().startswith("RH_"):
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def reset_login() -> None:
    """Forget the in-process login so the next login() really re-authenticates."""
    global _logged_in
    _logged_in = False


def login() -> None:
    global _logged_in
    if _logged_in:
        return
    _load_credentials()
    user, pw = os.environ.get("RH_USERNAME"), os.environ.get("RH_PASSWORD")
    if not user or not pw:
        raise GuardError(f"RH_USERNAME / RH_PASSWORD not set (environment or {CREDENTIALS})")
    mfa = None
    if os.environ.get("RH_TOTP_SECRET"):
        import pyotp
        mfa = pyotp.TOTP(os.environ["RH_TOTP_SECRET"]).now()
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(SESSION_DIR, 0o700)
    import contextlib
    with contextlib.redirect_stdout(sys.stderr):       # robin_stocks chatter must not corrupt JSON on stdout
        res = rh.login(user, pw, mfa_code=mfa, store_session=True,
                       pickle_path=str(SESSION_DIR), pickle_name="session")
    if not res or "access_token" not in res:   # robin_stocks prints "Login failed" and returns None
        raise GuardError("Robinhood login failed (network down, or session expired and needs re-login)")
    for p in SESSION_DIR.iterdir():
        os.chmod(p, 0o600)
    _logged_in = True


# ---------- reads ----------

HOURS = {"overnight": "all_day_hours", "extended": "extended_hours", "regular": "regular_hours"}


def phase(t=None) -> str:
    """Which session is trading now (ET clock): regular 9:30-16:00 Mon-Fri, extended 7:00-9:30 and 16:00-20:00
    Mon-Fri, overnight 20:00-4:00 from Sunday night to Friday morning (the 24 Hour Market), else closed."""
    from zoneinfo import ZoneInfo
    t = t or datetime.now(ZoneInfo("America/New_York"))
    hm, wd = (t.hour, t.minute), t.weekday()
    if wd < 5 and (9, 30) <= hm < (16, 0):
        return "regular"
    if wd < 5 and ((7, 0) <= hm < (9, 30) or (16, 0) <= hm < (20, 0)):
        return "extended"
    if (hm >= (20, 0) and wd in (6, 0, 1, 2, 3)) or (hm < (4, 0) and wd in (0, 1, 2, 3, 4)):
        return "overnight"
    return "closed"


def regular_hours_now() -> bool:
    """Is the regular session (9:30-16:00 ET, Mon-Fri) open by the clock? (Holidays: the quote decides.)"""
    from zoneinfo import ZoneInfo
    t = datetime.now(ZoneInfo("America/New_York"))
    return t.weekday() < 5 and (9, 30) <= (t.hour, t.minute) < (16, 0)


def price(symbol: str) -> float:
    """The live price: the regular session's last trade in regular hours; outside them (pre-market, after-hours,
    the overnight 24 Hour Market) the latest extended/overnight trade, if it is recent."""
    login()
    if not regular_hours_now():
        try:
            q = _quote_24_5(symbol)
            t = q.get("venue_last_non_reg_trade_time") or ""
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(t[:26].rstrip("Z") + "+00:00")).total_seconds()
            if q.get("last_non_reg_trade_price") and age < 30 * 60:
                return float(q["last_non_reg_trade_price"])
        except (ValueError, KeyError, TypeError):
            pass
    return float(rh.get_latest_price(symbol, includeExtendedHours=False)[0])


def live_account() -> dict:
    """The account exactly as Robinhood reports it now: {account, cash, buying_power, total_value, positions:
    [{symbol, qty, avg_cost, price}]}; prices are live (extended/overnight included outside regular hours)."""
    login()
    acct = limits()["account_number"]
    prof = rh.load_account_profile(account_number=acct) or {}
    if prof.get("portfolio_cash") is None:              # a failed response is not $0 cash (it hid the margin debit)
        raise RuntimeError("Robinhood returned no account profile (no cash figure); reading skipped")
    cash = float(prof["portfolio_cash"])
    raw = rh.get_open_stock_positions(account_number=acct)
    if raw is None:
        raise RuntimeError("Robinhood returned no position list; reading skipped")
    pos = []
    for p_ in raw:
        qty = float(p_["quantity"])
        if qty > 0:
            sym = rh.get_symbol_by_url(p_["instrument"])
            pos.append({"symbol": sym, "qty": qty, "avg_cost": float(p_.get("average_buy_price") or 0),
                        "price": price(sym)})
    # the Robinhood app's buying power (with margin) is 4x its "without margin" figure; robin_stocks' closest live
    # field for the latter is the portfolio's excess maintenance incl. uncleared deposits. For DISPLAY only.
    try:
        port = rh.load_portfolio_profile(account_number=acct) or {}
        unlev = float(port.get("excess_maintenance_with_uncleared_deposits"))
        est = round(max(0.0, 4 * unlev), 2)
    except (TypeError, ValueError):
        unlev = est = None
    return {"account": acct, "cash": round(cash, 2), "buying_power": float(prof.get("buying_power") or 0),
            "buying_power_est": est, "unleveraged_est": round(unlev, 2) if unlev is not None else None,
            "pending_deposits": float(prof.get("uncleared_deposits") or 0),
            "total_value": round(cash + sum(x["qty"] * x["price"] for x in pos), 2), "positions": pos}


def live_prices_md(symbols: list | None = None) -> str:
    """A table of every holding at the live price (overnight/extended included) vs Friday's/yesterday's close and cost."""
    login()
    acct = limits()["account_number"]
    rows, tot_now, tot_prev = [], 0.0, 0.0
    for p_ in rh.get_open_stock_positions(account_number=acct) or []:
        qty = float(p_["quantity"])
        if qty <= 0:
            continue
        sym = rh.get_symbol_by_url(p_["instrument"])
        if symbols and sym not in symbols:
            continue
        q = _quote_24_5(sym)
        prev = float(q.get("previous_close") or q.get("last_trade_price") or 0)
        bid, ask = float(q.get("bid_price") or 0), float(q.get("ask_price") or 0)
        now = price(sym)
        cost = float(p_.get("average_buy_price") or 0)
        tot_now += qty * now
        tot_prev += qty * prev
        rows.append(f"| {sym} | {qty:g} | {cost:,.2f} | {prev:,.2f} | {now:,.2f} | {bid:,.2f} / {ask:,.2f} | "
                    f"{(now / prev - 1) * 100 if prev else 0:+.2f}% | {(now / cost - 1) * 100 if cost else 0:+.2f}% | "
                    f"{qty * (now - prev):+,.2f} USD |")
    head = ("| ticker | shares | cost | prev close | live price | bid / ask | since close | vs cost | value change |\n"
            "|---|---|---|---|---|---|---|---|---|")
    return "\n".join([head] + rows + [f"\nHoldings now {tot_now:,.2f} USD vs {tot_prev:,.2f} USD at the close "
                                       f"({tot_now - tot_prev:+,.2f} USD)."])


def avg_cost(symbol: str) -> float | None:
    """Average cost per share of the account's position in symbol (None if not held)."""
    login()
    acct = limits()["account_number"]
    for p in rh.get_open_stock_positions(account_number=acct) or []:
        if float(p["quantity"]) > 0 and rh.get_symbol_by_url(p["instrument"]) == symbol.upper():
            return float(p.get("average_buy_price") or 0) or None
    return None


ALLOW_LOSS = False     # set only by the interactive CLI flag --user-approves-loss


def _oath(symbol: str, worst_price: float, what: str) -> None:
    """Oath of the Iron Purse: refuse any sell that could fill below average cost."""
    if not limits().get("iron_purse") or ALLOW_LOSS:
        return
    cost = avg_cost(symbol)
    if cost and worst_price < cost:
        raise GuardError(f"Oath of the Iron Purse: {what} at {worst_price:.2f} is below cost {cost:.2f} "
                         f"for {symbol.upper()}; the Fox never sells at a loss (the user can, by hand)")


def oath_floor(symbol: str) -> float | None:
    """The lowest price a sell may fill at under the Oath: average cost + iron_purse.min_lock_pct (as in the
    backtests and the trailing-width rule), or None when the Oath is off / not held."""
    if not limits().get("iron_purse") or ALLOW_LOSS:
        return None
    cost = avg_cost(symbol)
    if not cost:
        return None
    try:
        lock = float(json.loads((HERE.parent / "dreadfox" / "config.json").read_text())
                     .get("iron_purse", {}).get("min_lock_pct", 0.5))
    except (OSError, ValueError):
        lock = 0.5
    return round(cost * (1 + lock / 100), 4)


def positions() -> dict:
    """symbol -> quantity for open positions in the pinned account."""
    login()
    acct = limits()["account_number"]
    out = {}
    for p in rh.get_open_stock_positions(account_number=acct) or []:
        qty = float(p["quantity"])
        if qty > 0:
            out[rh.get_symbol_by_url(p["instrument"])] = qty
    return out


OPEN_STATES = {"new", "queued", "unconfirmed", "confirmed", "partially_filled"}
_sym_cache = {}


def _symbol(instrument_url: str) -> str:
    if instrument_url not in _sym_cache:
        _sym_cache[instrument_url] = rh.get_symbol_by_url(instrument_url)
    return _sym_cache[instrument_url]


def open_orders() -> list:
    """Open stock orders in the pinned account, filtered by state on the server
    (fast). robin_stocks' get_all_open_stock_orders scans the whole history
    (60+ pages here) and was observed to miss open orders."""
    from robin_stocks.robinhood.helper import request_get
    login()
    acct = limits()["account_number"]
    out = []
    for st in sorted(OPEN_STATES):
        url = f"https://api.robinhood.com/orders/?account_numbers={acct}&state={st}"
        while url:
            d = request_get(url, "regular") or {}
            out += [o for o in d.get("results", []) if o.get("state") in OPEN_STATES]
            url = d.get("next")
    return out


def _trailing_ids() -> set:
    """Order ids this broker placed as trailing stops (from its own journal)."""
    ids = set()
    if JOURNAL.exists():
        for line in JOURNAL.read_text().splitlines():
            if '"place_trailing_stop"' in line:
                rid = json.loads(line).get("response_id")
                if rid:
                    ids.add(rid)
    return ids


def is_trailing(o: dict, _ids: set | None = None) -> bool:
    """Robinhood's order listing has no trailing_peg field: a trailing stop shows a last_trail_price;
    orders this broker placed as trailing are also known by id."""
    return bool(o.get("trailing_peg") or o.get("last_trail_price")) or o.get("id") in (
        _ids if _ids is not None else _trailing_ids())


def open_stop_orders(symbol: str) -> list:
    """Fixed sell-stops only (trailing stops are listed by open_trailing_orders)."""
    return [o for o in open_orders()
            if o.get("side") == "sell" and o.get("trigger") == "stop" and not is_trailing(o)
            and _symbol(o["instrument"]) == symbol.upper()]


def open_trailing_orders(symbol: str) -> list:
    return [o for o in open_orders()
            if o.get("side") == "sell" and is_trailing(o) and _symbol(o["instrument"]) == symbol.upper()]


def fox_holdings() -> dict:
    """Shares the Fox itself bought in this account and has not yet sold
    (from the Dread Fox journal). The Fox may only ever sell these."""
    acct = limits()["account_number"]
    held = {}
    if not FOX_JOURNAL.exists():
        return held
    opens = {}
    for line in FOX_JOURNAL.read_text().splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("event") == "open" and e.get("account") == acct:
            opens[e["trade_id"]] = e
            held[e["symbol"]] = held.get(e["symbol"], 0) + float(e["qty"])
        elif e.get("event") == "close" and e.get("trade_id") in opens:
            o = opens[e["trade_id"]]
            held[o["symbol"]] = held.get(o["symbol"], 0) - float(o["qty"])
    return {k: v for k, v in held.items() if v > 0}


# ---------- shares of open enchanted-item trades ----------

ITEM_STATE = HERE.parent / "dreadfox" / "state" / "gadget_exec.json"
# who is selling: the item watcher ("item"), the Brink Ward's margin rescue ("ward") or a sell the user approved
# ("user") may sell shares of open item trades; anyone else (the Fox, his stops, the ratchet) may not
_SELLER = contextvars.ContextVar("dreadfox_seller", default=None)
CAN_SELL_ITEM_SHARES = ("item", "ward", "user")


@contextlib.contextmanager
def selling_as(who: str):
    tok = _SELLER.set(who)
    try:
        yield
    finally:
        _SELLER.reset(tok)


def item_locked() -> dict:
    """{SYM: shares} held by open enchanted-item trades: only the item's own sell rules close those (the user's
    rule, 2026-12-07)."""
    try:
        st = json.loads(ITEM_STATE.read_text())
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in st.items():
        tr = (v or {}).get("trade")
        if tr:
            sym = k.split("|")[-1].upper()
            out[sym] = out.get(sym, 0) + float(tr.get("qty", 0))
    return out


# ---------- guard ----------

def _guard(symbol: str, side: str, qty: float, ref_price: float) -> dict:
    lim = limits()
    symbol = symbol.upper()
    if KILL_SWITCH.exists() or (HERE.parent / "dreadfox" / "KILL").exists():
        raise GuardError("trading paused (kill switch / widget Pause)")
    if symbol not in [s.upper() for s in lim["allowlist"]]:
        raise GuardError(f"{symbol} not in allowlist")
    if qty <= 0 or qty != int(qty):
        raise GuardError("quantity must be a positive whole number of shares")
    if side == "buy":
        if not lim.get("trading_allowed", True):
            raise GuardError("trading not allowed (critical health): exits only")
        from dreadfox import wards
        why = wards.blocking()
        if why:
            raise GuardError(why)
        notional = qty * ref_price       # no per-order dollar cap (the user's call): budgets, slots and wards limit
        slot = (lim.get("asset_slots") or {}).get(symbol)
        sl = (lim.get("slots") or {}).get(slot or "", {})
        if sl.get("item_cap") is not None:             # weight: one holding / the whole slot vs the ceiling
            cur = float((sl.get("values") or {}).get(symbol, 0.0))
            if cur + notional > sl["item_cap"]:
                raise GuardError(f"overweight: {symbol} would weigh ${cur + notional:,.0f}, over its limit "
                                 f"${sl['item_cap']:,.0f} (one {slot} may be at most its share of the exposure ceiling)")
            if float(sl.get("weight", 0)) + notional > sl["total_cap"]:
                raise GuardError(f"overweight: {slot}s would weigh ${float(sl['weight']) + notional:,.0f}, over their "
                                 f"limit ${sl['total_cap']:,.0f}; trim before adding")
        if symbol not in positions() and sl.get("full"):
            raise GuardError(f"encumbered: {slot} slots {sl.get('used')}/{sl.get('cap')} are full "
                             f"({', '.join(sl.get('items', []))}); free one before equipping {symbol}")
    if side == "sell":
        held = positions().get(symbol, 0)
        if lim.get("sell_scope", "fox_only") == "any":
            sellable = held                       # user allowed the Fox to manage all shares
        else:
            sellable = min(held, fox_holdings().get(symbol, 0))
        locked = 0 if _SELLER.get() in CAN_SELL_ITEM_SHARES else item_locked().get(symbol, 0)
        if locked:                                # an open enchanted-item trade's shares: its own sell rules only
            sellable = max(0, sellable - locked)
        if qty > sellable:
            raise GuardError(f"sell {qty} {symbol} refused: sellable {sellable:g} "
                             f"(account holds {held:g}, sell_scope={lim.get('sell_scope', 'fox_only')}"
                             + (f"; {locked:g} belong to an open enchanted-item trade, closed only by the item's own "
                                "sell rules" if locked else "") + ")")
    try:                                          # custom guard spells the Fox made on the user's command
        from dreadfox import spells
        why = spells.custom_block(symbol, side, qty, ref_price, held_qty=lambda: positions().get(symbol, 0),
                                  equity=_equity)
    except Exception as e:                        # a rule that can't be checked holds the order
        why = f"custom spells could not be checked ({type(e).__name__}: {e})"
    if why:
        raise GuardError(why)
    return lim


def _equity() -> float:
    """Account value from the app's latest account snapshot (for custom spells' % caps)."""
    a = json.loads((HERE.parent / "dreadfox" / "state" / "account.json").read_text())
    return float(a["cash"]) + sum(float(p["qty"]) * float(p["price"]) for p in a["positions"])


def _send(fn, desc: dict, *args, **kwargs):
    lim = limits()
    if not lim.get("live", False):
        journal("DRY_RUN", **desc)
        return {"dry_run": True, **desc}
    res = fn(*args, account_number=lim["account_number"], **kwargs)
    journal("SENT", **desc, response_id=(res or {}).get("id"), state=(res or {}).get("state"),
            detail=(res or {}).get("detail"))
    return res


# ---------- writes ----------

def buy_market(symbol: str, qty: int, reason: str = ""):
    if is_overnight() or not regular_hours_now():         # by the clock: chat runs set no session
        raise GuardError("market orders are only for regular hours: outside them use a virtual trailing order "
                         "(vtrail-buy SYM QTY [PCT])")
    login()
    px = price(symbol)
    _guard(symbol, "buy", qty, px)
    desc = {"action": "buy_market", "symbol": symbol.upper(), "qty": qty, "ref_price": px, "reason": reason}
    res = _send(rh.order_buy_market, desc, symbol.upper(), qty, timeInForce="gfd")
    if limits().get("live", False) and not (res or {}).get("id"):      # refused: nothing was placed
        detail = (res or {}).get("detail") or (json.dumps(res)[:200] if res else "no response")
        raise OrderRejected(f"Robinhood refused the buy of {qty} {symbol.upper()}: {detail}",
                            max_qty_from_refusal(detail))
    return res


def place_stop(symbol: str, qty: int, stop_price: float, reason: str = ""):
    if is_overnight():
        raise GuardError("stop and trailing-stop orders do not work in the overnight session: use a virtual trailing "
                         "stop (vtrail-sell SYM QTY PCT) or sell with a limit (overnight-sell SYM QTY [PRICE])")
    login()
    px = price(symbol)
    if positions().get(symbol.upper(), 0) <= 0:          # not held: this was meant as a (trailing) buy
        raise GuardError(f"stop orders only sell shares you hold ({symbol.upper()} is not held). To buy on a "
                         "rebound use a virtual trailing buy at any hour: vtrail-buy SYM QTY [PCT] \"<why>\"")
    _guard(symbol, "sell", qty, px)
    if stop_price >= px:
        raise GuardError(f"stop {stop_price} must be below current price {px}")
    _oath(symbol, stop_price, "stop")
    desc = {"action": "place_stop", "symbol": symbol.upper(), "qty": qty,
            "stop_price": round(stop_price, 2), "ref_price": px, "reason": reason}
    return _send(rh.order_sell_stop_loss, desc, symbol.upper(), qty, round(stop_price, 2), timeInForce="gtc")


def raise_stop(symbol: str, new_stop: float, reason: str = ""):
    """Move an existing stop UP only: cancel the old one, place the new one."""
    if is_overnight():
        raise GuardError("stop and trailing-stop orders do not work in the overnight session: use a virtual trailing "
                         "stop (vtrail-sell SYM QTY PCT) or sell with a limit (overnight-sell SYM QTY [PRICE])")
    login()
    symbol = symbol.upper()
    existing = open_stop_orders(symbol)
    if not existing:
        raise GuardError(f"no open stop for {symbol}")
    old = existing[0]
    old_stop = float(old["stop_price"])
    if new_stop <= old_stop:
        raise GuardError(f"new stop {new_stop} not above existing {old_stop}; stops only move up")
    qty = int(float(old["quantity"]))
    px = price(symbol)
    _guard(symbol, "sell", qty, px)
    if new_stop >= px:
        raise GuardError(f"new stop {new_stop} must be below current price {px}")
    if not limits().get("live", False):
        journal("DRY_RUN", action="raise_stop", symbol=symbol, old_stop=old_stop,
                new_stop=round(new_stop, 2), qty=qty, reason=reason)
        return {"dry_run": True}
    rh.cancel_stock_order(old["id"])
    journal("CANCELLED", symbol=symbol, order_id=old["id"], old_stop=old_stop)
    for _ in range(10):  # wait for shares to be released before re-placing
        time.sleep(1)
        if rh.get_stock_order_info(old["id"]).get("state") == "cancelled":
            break
    return place_stop(symbol, qty, new_stop, reason=f"raise from {old_stop}: {reason}")


def _cancel_stops(symbol: str) -> list:
    """Cancel open sell stops for symbol and wait until the shares are released."""
    ids = []
    for o in open_stop_orders(symbol):
        rh.cancel_stock_order(o["id"])
        journal("CANCELLED", symbol=symbol, order_id=o["id"], stop=o.get("stop_price"))
        ids.append(o["id"])
    for oid in ids:
        for _ in range(15):
            time.sleep(1)
            if rh.get_stock_order_info(oid).get("state") == "cancelled":
                break
    return ids


def trail_amount(px: float, trail_pct: float) -> float:
    """The trail in dollars for Robinhood (trailing_peg type "price"). Percent pegs must be whole numbers ("Trailing
    peg must be an integer", 2026-12-01), which would round 1.34% to 1% or 0.61% up to Robinhood's 1% minimum and
    could break the Oath; a dollar peg keeps the exact width, to the cent."""
    return max(0.01, round(float(px) * float(trail_pct) / 100, 2))


def place_trailing_stop(symbol: str, qty: int, trail_pct: float, reason: str = ""):
    """Robinhood-native trailing stop (follows the price up continuously, never down), sent as a dollar trail of
    trail_pct % of the current price. Raises GuardError when Robinhood refuses it, so no caller mistakes a rejection
    for a working stop."""
    if is_overnight():
        raise GuardError("stop and trailing-stop orders do not work in the overnight session: use a virtual trailing "
                         "stop (vtrail-sell SYM QTY PCT) or sell with a limit (overnight-sell SYM QTY [PRICE])")
    from robin_stocks.robinhood import orders as rh_orders
    login()
    px = price(symbol)
    amt = trail_amount(px, trail_pct)
    _guard(symbol, "sell", qty, px)
    _oath(symbol, px - amt, f"trailing stop ${amt:.2f} ({trail_pct}%) (could fill)")
    desc = {"action": "place_trailing_stop", "symbol": symbol.upper(), "qty": qty, "trail_pct": trail_pct,
            "trail_amount": amt, "ref_price": px, "reason": reason}
    res = _send(lambda *a, account_number=None, **k: rh_orders.order_trailing_stop(
                    symbol.upper(), qty, "sell", amt, trailType="amount",
                    account_number=account_number, timeInForce="gtc"), desc)
    if limits().get("live", False) and not (res or {}).get("id"):
        journal("REJECTED", action="place_trailing_stop", symbol=symbol.upper(), qty=qty, trail_amount=amt,
                detail=json.dumps(res)[:300] if res else "no response")
        raise GuardError(f"Robinhood refused the ${amt:.2f} trailing stop on {qty} {symbol.upper()}: "
                         + (json.dumps(res)[:200] if res else "no response"))
    return res


def _restore_stops(symbol: str, old: list, why: str):
    """Put back fixed stops cancelled just before a trailing stop Robinhood then refused: the shares never stay
    unprotected."""
    for o in old:
        try:
            place_stop(symbol, int(float(o["quantity"])), float(o["stop_price"]), f"restored: {why}")
        except Exception as e:
            journal("RESTORE_FAILED", symbol=symbol.upper(), stop=o.get("stop_price"), detail=str(e)[:200])


def switch_to_trailing(symbol: str, qty: int, trail_pct: float, reason: str = ""):
    """+goal reached: replace the fixed stop with a native trailing stop (outside regular hours: a virtual one)."""
    if not regular_hours_now():
        from rh_individual import vtrail
        return vtrail.create("sell", symbol, qty, trail_pct, reason + " (virtual: outside regular hours)")
    if is_overnight():
        raise GuardError("stop and trailing-stop orders do not work in the overnight session: use a virtual trailing "
                         "stop (vtrail-sell SYM QTY PCT) or sell with a limit (overnight-sell SYM QTY [PRICE])")
    login()
    if not limits().get("live", False):
        journal("DRY_RUN", action="switch_to_trailing", symbol=symbol.upper(), qty=qty, trail_pct=trail_pct)
        return {"dry_run": True}
    _oath(symbol, price(symbol) * (1 - trail_pct / 100), f"trailing stop {trail_pct}% (could fill)")
    old = open_stop_orders(symbol.upper())
    _cancel_stops(symbol.upper())
    try:
        return place_trailing_stop(symbol, qty, trail_pct, reason)
    except GuardError as e:
        _restore_stops(symbol, old, f"the trailing stop was refused ({e})")
        raise


def auto_trail(symbol: str) -> float:
    """Trailing width right now: 2x hourly ATR (config atr), narrowed by the Oath if needed."""
    from dreadfox import game, signals
    c = game.cfg()
    px = price(symbol)
    atr = signals.intraday_atr(rh, symbol, c.get("atr", {}))
    cost = avg_cost(symbol) or 0.0
    t = signals.trail_pct(atr, px, cost, c.get("atr", {}), c.get("iron_purse") if limits().get("iron_purse") else None)
    journal("AUTO_TRAIL", symbol=symbol.upper(), price=px, cost=cost, **{k: v for k, v in t.items()})
    if not t.get("trail_pct"):
        raise GuardError(f"no trailing width for {symbol.upper()}: {t.get('reason')}")
    return float(t["trail_pct"])


def scale_out(symbol: str, qty: int, trail_pct, reason: str = ""):
    """Sell `qty` shares through a native trailing stop (ATR width chosen by the plan) and keep the
    rest protected: the fixed stop is cancelled, the trailing stop placed on qty, and the fixed stop
    re-placed at its old price on the remaining whole shares (shares can't sit in two sell orders).
    Outside regular hours: the app's virtual trailing stop (rh_individual/vtrail.py) instead."""
    if not regular_hours_now():
        from rh_individual import vtrail
        pct = auto_trail(symbol) if str(trail_pct).lower() == "auto" else float(trail_pct)
        return vtrail.create("sell", symbol, qty, pct, reason + " (virtual: outside regular hours)")
    if is_overnight():
        raise GuardError("stop and trailing-stop orders do not work in the overnight session: use a virtual trailing "
                         "stop (vtrail-sell SYM QTY PCT) or sell with a limit (overnight-sell SYM QTY [PRICE])")
    login()
    symbol = symbol.upper()
    trail_pct = auto_trail(symbol) if str(trail_pct).lower() == "auto" else float(trail_pct)
    px = price(symbol)
    _guard(symbol, "sell", qty, px)
    _oath(symbol, px * (1 - trail_pct / 100), f"trailing stop {trail_pct}% (could fill)")
    held = int(positions().get(symbol, 0))
    in_trailing = sum(int(float(o["quantity"])) for o in open_trailing_orders(symbol))
    if qty > held - in_trailing:
        raise GuardError(f"scale-out {qty} {symbol}: only {held - in_trailing} whole shares not already trailing")
    if not limits().get("live", False):
        journal("DRY_RUN", action="scale_out", symbol=symbol, qty=qty, trail_pct=trail_pct, reason=reason)
        return {"dry_run": True}
    old = open_stop_orders(symbol)
    old_stop = max((float(o["stop_price"]) for o in old), default=None)
    _cancel_stops(symbol)
    try:
        res = place_trailing_stop(symbol, qty, trail_pct, reason)
    except GuardError as e:                             # refused: the cancelled stop goes back on every share
        _restore_stops(symbol, old, f"scale-out's trailing stop was refused ({e})")
        raise
    rest = held - in_trailing - qty
    if old_stop and rest >= 1 and old_stop < px:
        place_stop(symbol, rest, old_stop, f"re-placed on the {rest} shares kept after scale-out")
    return res


def limit_sell(symbol: str, qty: int, limit_price: float, reason: str = "", extended: bool = False,
               tif: str = "gtc"):
    """Limit sell (take-profit / Twilight Exit). The Oath allows it only at or above average cost.
    extended=True lets it fill in pre/after-hours (use tif='gfd')."""
    if is_overnight():
        raise GuardError("overnight, sell with overnight-sell (a 24 Hour Market limit), not limit-sell")
    if extended:
        _vtrail_only("an extended-hours limit-sell")
    login()
    px = price(symbol)
    _guard(symbol, "sell", qty, px)
    _oath(symbol, limit_price, "limit sell")
    desc = {"action": "limit_sell", "symbol": symbol.upper(), "qty": qty, "limit_price": round(limit_price, 2),
            "ref_price": px, "extended": extended, "reason": reason}
    return _send(rh.order_sell_limit, desc, symbol.upper(), qty, round(limit_price, 2), timeInForce=tif,
                 extendedHours=extended)


def cancel_sells(symbol: str) -> list:
    """Cancel every open sell order (stops, trailing, limits) for symbol and wait for the shares."""
    login()
    ids = []
    for o in open_orders():
        if o.get("side") == "sell" and _symbol(o["instrument"]) == symbol.upper():
            if limits().get("live", False):
                rh.cancel_stock_order(o["id"])
            journal("CANCELLED", symbol=symbol.upper(), order_id=o["id"], kind=o.get("type"), trigger=o.get("trigger"))
            ids.append(o["id"])
    for oid in ids:
        for _ in range(15):
            time.sleep(1)
            if not limits().get("live", False) or rh.get_stock_order_info(oid).get("state") == "cancelled":
                break
    return ids


def scalp(symbol: str, qty: int, tp_pct: float, reason: str = ""):
    """Quick Strike: market buy, wait for the fill, then a GTC limit sell at fill x (1 + tp_pct)."""
    symbol = symbol.upper()
    res = buy_market(symbol, qty, f"Quick Strike: {reason}")
    if not limits().get("live", False):
        return {"dry_run": True}
    detail = json.dumps(res or {}).lower()
    if "day trade" in detail or "pattern day" in detail:
        raise GuardError(f"Robinhood refused a day trade: {(res or {}).get('detail')}")
    oid = (res or {}).get("id")
    fill = None
    for _ in range(30):
        time.sleep(2)
        st = order_status(oid)
        if st.get("state") == "filled":
            fill = float(st["average_price"])
            break
        if st.get("state") in ("cancelled", "rejected", "failed"):
            raise GuardError(f"scalp buy {st.get('state')}: {st}")
    if fill is None:
        raise GuardError(f"scalp buy {oid} not filled within 60 s; check it with `broker order {oid}`")
    target = round(fill * (1 + tp_pct / 100), 2)
    sell = limit_sell(symbol, qty, target, f"Quick Strike target +{tp_pct}%")
    out = {"buy_order_id": oid, "fill": fill, "sell_order_id": (sell or {}).get("id"), "target": target, "qty": qty}
    journal("SCALP", symbol=symbol, **out)
    return out


def exit_market(symbol: str, qty: int, reason: str = ""):
    """Close a raid now (time stop): cancel its stop, then sell at market."""
    if is_overnight() or not regular_hours_now():
        raise GuardError("market orders are only for regular hours: outside them use a virtual trailing order "
                         "(vtrail-sell SYM QTY [PCT])")
    login()
    px = price(symbol)
    if not limits().get("live", False):
        journal("DRY_RUN", action="exit_market", symbol=symbol.upper(), qty=qty, ref_price=px, reason=reason)
        return {"dry_run": True}
    _oath(symbol, px, "market exit")
    _cancel_stops(symbol.upper())
    _guard(symbol, "sell", qty, px)
    desc = {"action": "exit_market", "symbol": symbol.upper(), "qty": qty, "ref_price": px, "reason": reason}
    return _send(rh.order_sell_market, desc, symbol.upper(), qty, timeInForce="gfd")


def order_status(order_id: str) -> dict:
    login()
    o = rh.get_stock_order_info(order_id) or {}
    return {k: o.get(k) for k in ("id", "state", "side", "quantity", "cumulative_quantity",
                                  "average_price", "stop_price", "type", "trigger", "updated_at")}


def cancel(order_id: str, reason: str = ""):
    login()
    if not limits().get("live", False):
        journal("DRY_RUN", action="cancel", order_id=order_id, reason=reason)
        return {"dry_run": True}
    res = rh.cancel_stock_order(order_id)
    journal("CANCELLED", order_id=order_id, reason=reason)
    return res


# ---------- the overnight session (Robinhood 24 Hour Market: Sunday-Thursday 18:00-02:00 MT) ----------
# Only limit orders fill overnight, stops and trailing stops do not trigger, and spreads are wider. Settings:
# dreadfox/config.json "overnight" (locked: the user's): size_pct of the normal per-order cap, max_spread_pct,
# walk_steps (re-pricing steps from the midpoint toward the far side), wait_s per step.

def overnight_cfg() -> dict:
    try:
        c = json.loads((HERE.parent / "dreadfox" / "config.json").read_text()).get("overnight", {})
    except (OSError, ValueError):
        c = {}
    return {"size_pct": float(c.get("size_pct", 50)), "max_spread_pct": float(c.get("max_spread_pct", 1.0)),
            "walk_steps": int(c.get("walk_steps", 3)), "wait_s": int(c.get("wait_s", 45)),
            "vtrail_default_pct": float(c.get("vtrail_default_pct", 1.0)),
            "allow_direct_limits": bool(c.get("allow_direct_limits", False))}


def is_overnight() -> bool:
    return os.environ.get("DREADFOX_SESSION") == "overnight"


def _quote_24_5(symbol: str) -> dict:
    """The live quote including the 24 Hour Market (robin_stocks' get_quotes only shows the regular session's)."""
    from robin_stocks.robinhood.helper import request_get
    d = request_get(f"https://api.robinhood.com/marketdata/quotes/?bounds=24_5&symbols={symbol.upper()}",
                    "regular") or {}
    return ((d.get("results") or [None])[0]) or {}


def quote(symbol: str, max_age_s: int = 300) -> dict:
    """{bid, ask, mid, spread_pct, at} from Robinhood's live quote (overnight venue included); refused if stale."""
    login()
    q = _quote_24_5(symbol)
    bid, ask = float(q.get("bid_price") or 0), float(q.get("ask_price") or 0)
    if bid <= 0 or ask <= 0 or ask < bid:
        raise GuardError(f"{symbol.upper()}: no usable bid/ask right now (bid {bid}, ask {ask})")
    at = q.get("venue_bid_time") or q.get("updated_at")
    if at and max_age_s:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(at[:26].rstrip("Z") + "+00:00")).total_seconds()
        except ValueError:
            age = 0
        if age > max_age_s:
            raise GuardError(f"{symbol.upper()}: the quote is {age / 60:.0f} min old (is the overnight market open?)")
    mid = (bid + ask) / 2
    return {"bid": bid, "ask": ask, "mid": round(mid, 4), "spread_pct": round((ask - bid) / mid * 100, 3), "at": at}


def _all_day_ok(symbol: str):
    login()
    x = (rh.get_instruments_by_symbols([symbol.upper()]) or [None])[0] or {}
    if x.get("all_day_tradability") != "tradable":
        raise GuardError(f"{symbol.upper()} does not trade in Robinhood's overnight session")


def all_day_tradable(symbol: str, max_age_days: int = 1) -> bool:
    """Robinhood's all_day_tradability for a ticker (the overnight 24 Hour Market), cached a day in
    dreadfox/state/tradability.json (the backtester reads the same file through dreadfox.bars.all_day)."""
    f = HERE.parent / "dreadfox" / "state" / "tradability.json"
    sym = symbol.upper()
    try:
        cache = json.loads(f.read_text())
    except (OSError, ValueError):
        cache = {}
    today = datetime.now(timezone.utc).date()
    v = cache.get(sym)
    if v and (today - datetime.fromisoformat(v["day"]).date()).days < max_age_days:
        return bool(v["all_day"])
    login()
    x = (rh.get_instruments_by_symbols([sym]) or [None])[0] or {}
    ok = x.get("all_day_tradability") == "tradable"
    cache[sym] = {"all_day": ok, "day": today.isoformat()}
    f.write_text(json.dumps(cache, indent=1, sort_keys=True))
    return ok


def session_order(side: str, symbol: str, qty: int, reason: str = "") -> dict:
    """An enchanted item's buy or sell OUTSIDE regular hours (pre-market, after-hours, the overnight 24 Hour
    Market): a limit order for the current session at the bid/ask midpoint, walked toward the ask (buy) or the bid
    (sell); whatever has not filled at the last step is cancelled, so no order is left behind. Every guard applies
    (kill switch, allowlist, wards, caps, the Oath: sells never below cost + the minimum lock), the spread must be
    within overnight.max_spread_pct, and overnight buys are at most overnight.size_pct % of the per-order cap.
    The user chose direct limit orders for items (2026-12-02); the Fox's own off-hours trades stay virtual-trail
    only. Returns {filled, avg_price, order_id, state} (filled = shares actually bought or sold)."""
    ph = phase()
    if ph == "regular":
        raise GuardError("regular hours: use a market order")
    if ph == "closed":
        raise GuardError("no session is trading now")
    if ph == "overnight":
        _all_day_ok(symbol)
    q = quote(symbol)
    oc = overnight_cfg()
    if q["spread_pct"] > oc["max_spread_pct"]:
        raise GuardError(f"{symbol.upper()} spread {q['spread_pct']}% is wider than {oc['max_spread_pct']}%; waiting")
    floor = None
    if side == "buy":
        lim = _guard(symbol, "buy", qty, q["ask"])
        if ph == "overnight":
            cap = lim["max_dollars_per_order"] * oc["size_pct"] / 100
            if qty * q["ask"] > cap:
                raise GuardError(f"overnight buy ${qty * q['ask']:.2f} is over the overnight cap ${cap:.2f}")
    else:
        _guard(symbol, "sell", qty, q["bid"])
        floor = oath_floor(symbol)
        if floor and q["mid"] < floor:
            raise GuardError(f"Oath of the Iron Purse: {symbol.upper()} mid {q['mid']:.2f} is under the floor "
                             f"{floor:.2f}; waiting")
    out = _walk(side, symbol, qty, q, None, reason, floor=floor, hours=HOURS[ph])
    oid = out.get("order_id")
    if not limits().get("live", False) or not oid:
        return {"filled": qty, "avg_price": q["mid"], "order_id": oid, "state": "dry_run", "dry_run": True}
    st = order_status(oid)
    if st.get("state") != "filled":
        cancel(oid, "enchanted item: unfilled remainder at the last price step")
        time.sleep(2)
        st = order_status(oid)
    return {"filled": float(st.get("cumulative_quantity") or 0), "avg_price": float(st.get("average_price") or 0)
            or q["mid"], "order_id": oid, "state": st.get("state")}


def _limit(side: str, symbol: str, qty: int, px: float, desc: dict, hours: str = "all_day_hours"):
    """A limit order for a session (robin_stocks' generic order(): the only call that takes market_hours)."""
    return _send(rh.order, desc, symbol.upper(), qty, side, limitPrice=round(px, 2), timeInForce="gfd",
                 extendedHours=hours != "regular_hours", market_hours=hours)


def _walk(side: str, symbol: str, qty: int, q: dict, limit_price: float | None, reason: str, floor=None,
          hours: str = "all_day_hours") -> dict:
    """Place a limit at the midpoint (or the given price) and, if it does not fill, re-price in steps toward
    the far side (ask for buys, bid for sells; sells never below `floor`)."""
    oc = overnight_cfg()
    far = q["ask"] if side == "buy" else q["bid"]
    if limit_price is not None:
        prices = [limit_price]                                   # the Fox's own price: placed once, no walk
    else:
        n = max(1, oc["walk_steps"])
        prices = [q["mid"] + (far - q["mid"]) * i / n for i in range(n + 1)]
    if floor is not None:
        prices = [max(p, floor) for p in prices]
    out = {"symbol": symbol.upper(), "side": side, "qty": qty, "steps": []}
    for i, px in enumerate(prices):
        desc = {"action": f"overnight_{side}", "symbol": symbol.upper(), "qty": qty, "limit_price": round(px, 2),
                "bid": q["bid"], "ask": q["ask"], "step": i, "reason": reason}
        res = _limit(side, symbol, qty, px, desc, hours)
        oid = (res or {}).get("id")
        out["steps"].append({"price": round(px, 2), "order_id": oid})
        if not limits().get("live", False) or not oid:
            out["result"] = res
            return out
        state = None
        for _ in range(max(1, oc["wait_s"] // 3)):
            time.sleep(3)
            state = order_status(oid).get("state")
            if state in ("filled", "cancelled", "rejected", "failed"):
                break
        out["state"], out["order_id"] = state, oid
        if state == "filled" or i == len(prices) - 1 or state in ("rejected", "failed"):
            return out                                           # the last step stays working if unfilled
        cancel(oid, f"overnight re-price step {i + 1}")
        time.sleep(2)
        if order_status(oid).get("state") == "filled":           # filled while cancelling
            out["state"] = "filled"
            return out
    return out


def _vtrail_only(what: str):
    """Outside regular hours the Fox trades only through virtual trailing orders (the user's rule, 2026-11-29)."""
    if not regular_hours_now() and not overnight_cfg().get("allow_direct_limits"):
        raise GuardError(f"outside regular hours {what} is not used: use a virtual trailing order instead "
                         "(vtrail-buy SYM QTY [PCT] / vtrail-sell SYM QTY [PCT]; PCT defaults to "
                         f"{overnight_cfg()['vtrail_default_pct']:g}%)")


def overnight_buy(symbol: str, qty: int, limit_price: float | None = None, reason: str = ""):
    """Overnight limit buy: at most size_pct % of the normal per-order cap; refused if the spread is too wide."""
    if not is_overnight():
        raise GuardError("overnight-buy is only for the overnight session (use `buy` in regular hours)")
    _vtrail_only("overnight-buy")
    _all_day_ok(symbol)
    q = quote(symbol)
    oc = overnight_cfg()
    if q["spread_pct"] > oc["max_spread_pct"]:
        raise GuardError(f"{symbol.upper()} spread {q['spread_pct']}% is wider than {oc['max_spread_pct']}%: no "
                         "overnight buy")
    worst = limit_price if limit_price is not None else q["ask"]
    lim = _guard(symbol, "buy", qty, worst)
    cap = lim["max_dollars_per_order"] * oc["size_pct"] / 100
    if qty * worst > cap:
        raise GuardError(f"overnight buy ${qty * worst:.2f} exceeds the overnight cap ${cap:.2f} "
                         f"({oc['size_pct']:g}% of ${lim['max_dollars_per_order']})")
    return _walk("buy", symbol, qty, q, limit_price, reason)


def overnight_sell(symbol: str, qty: int, limit_price: float | None = None, reason: str = ""):
    """Overnight limit sell (take profit / exit). The Oath applies: never below average cost."""
    if not is_overnight():
        raise GuardError("overnight-sell is only for the overnight session (use limit-sell in regular hours)")
    _vtrail_only("overnight-sell")
    _all_day_ok(symbol)
    q = quote(symbol)
    _guard(symbol, "sell", qty, q["bid"])
    worst = limit_price if limit_price is not None else q["bid"]
    floor = oath_floor(symbol)
    if floor and (limit_price if limit_price is not None else q["mid"]) < floor:
        raise GuardError(f"Oath of the Iron Purse: {symbol.upper()} at {(limit_price or q['mid']):.2f} is under the "
                         f"floor {floor:.2f} (cost + the minimum lock); waiting")
    return _walk("sell", symbol, qty, q, limit_price, reason, floor=floor)


def replace_order(order_id: str, new_price: float, reason: str = ""):
    """Change an open limit order's price: cancel it, then place the same order at the new price (every guard
    and the Oath check the new one). Overnight orders stay overnight orders."""
    login()
    o = rh.get_stock_order_info(order_id) or {}
    if o.get("state") not in OPEN_STATES:
        raise GuardError(f"order {order_id} is not open ({o.get('state')})")
    if o.get("type") != "limit" or o.get("trigger") != "immediate":
        raise GuardError(f"only limit orders can be changed (this one is {o.get('type')}/{o.get('trigger')}); "
                         "cancel it and place a new one")
    sym, side = _symbol(o["instrument"]), o["side"]
    qty = int(float(o["quantity"]) - float(o.get("cumulative_quantity") or 0))
    overnight = o.get("market_hours") == "all_day_hours"
    if side == "buy":
        lim = _guard(sym, "buy", qty, new_price)
        if overnight and qty * new_price > lim["max_dollars_per_order"] * overnight_cfg()["size_pct"] / 100:
            raise GuardError("the new price takes it over the overnight cap")
    else:
        _guard(sym, "sell", qty, new_price)
        _oath(sym, new_price, "changed limit sell")
    cancel(order_id, f"changed to {new_price}: {reason}")
    time.sleep(2)
    if order_status(order_id).get("state") == "filled":
        return {"filled_before_change": order_id}
    desc = {"action": f"replace_{side}", "symbol": sym, "qty": qty, "limit_price": round(new_price, 2),
            "replaces": order_id, "reason": reason}
    if overnight:
        return _limit(side, sym, qty, new_price, desc)
    fn = rh.order_buy_limit if side == "buy" else rh.order_sell_limit
    ext = bool(o.get("extended_hours"))
    return _send(fn, desc, sym, qty, round(new_price, 2), timeInForce=o.get("time_in_force") or "gfd",
                 extendedHours=ext)


def open_orders_brief() -> list:
    return [{"id": o["id"], "symbol": _symbol(o["instrument"]), "side": o["side"], "qty": o["quantity"],
             "type": o.get("type"), "trigger": o.get("trigger"), "price": o.get("price"),
             "stop_price": o.get("stop_price"), "state": o["state"], "market_hours": o.get("market_hours")}
            for o in open_orders()]


# ---------- CLI ----------

def _vt():
    from rh_individual import vtrail
    return vtrail


def _pct_reason(rest) -> tuple:
    """[PCT] reason...: the trail in % (default overnight.vtrail_default_pct)."""
    p_, r = _px_reason(rest)
    return (p_ if p_ is not None else overnight_cfg()["vtrail_default_pct"]), r


def _px_reason(rest) -> tuple:
    """[price] reason...: an optional limit price first (else the midpoint walk)."""
    rest = list(rest)
    try:
        return float(rest[0]), " ".join(rest[1:])
    except (IndexError, ValueError):
        return None, " ".join(rest)


# ---------- reads that stand in for the Robinhood connector (local models have no connector) ----------

def historicals(symbol: str, interval: str = "day", span: str = "3month") -> list:
    """OHLCV bars, like the connector's get_equity_historicals: [{date, open, high, low, close, volume}].
    interval: 5minute|10minute|hour|day|week; span: day|week|month|3month|year|5year."""
    login()
    rows = rh.get_stock_historicals(symbol.upper(), interval=interval, span=span,
                                    bounds="extended" if span == "day" else "regular") or []   # Robinhood's rule
    return [{"date": r["begins_at"][:16].replace("T", " ") if interval not in ("day", "week") else r["begins_at"][:10],
             "open": float(r["open_price"]), "high": float(r["high_price"]), "low": float(r["low_price"]),
             "close": float(r["close_price"]), "volume": int(r.get("volume") or 0)} for r in rows if r]


def earnings(symbol: str) -> list:
    """Earnings reports, like the connector's get_earnings_results / calendar: the last four and any upcoming."""
    login()
    out = []
    for e in rh.get_earnings(symbol.upper()) or []:
        rep, eps = e.get("report") or {}, e.get("eps") or {}
        out.append({"year": e.get("year"), "quarter": e.get("quarter"), "date": rep.get("date"),
                    "timing": rep.get("timing"), "verified": rep.get("verified"),
                    "eps_estimate": eps.get("estimate"), "eps_actual": eps.get("actual")})
    today = datetime.now().strftime("%Y-%m-%d")
    past = [x for x in out if x["date"] and x["date"] < today][-4:]
    return past + [x for x in out if not x["date"] or x["date"] >= today]


def fundamentals(symbol: str) -> dict:
    """Key fundamentals, like the connector's get_equity_fundamentals."""
    login()
    f = (rh.get_fundamentals(symbol.upper()) or [{}])[0] or {}
    keep = ("open", "high", "low", "volume", "average_volume", "high_52_weeks", "low_52_weeks", "market_cap",
            "pe_ratio", "pb_ratio", "dividend_yield", "shares_outstanding", "sector", "industry", "description")
    return {k: f.get(k) for k in keep if f.get(k) not in (None, "")}


def main(argv):
    cmds = {
        "login": lambda: (login(), print("logged in; session saved to", SESSION_DIR)),
        "fox-holdings": lambda: print(json.dumps(fox_holdings(), indent=2)),
        "price": lambda s: print(price(s)),
        "positions": lambda: print(json.dumps(positions(), indent=2)),
        "stops": lambda s: print(json.dumps(open_stop_orders(s), indent=2)),
        "buy": lambda s, q, *r: print(buy_market(s, int(q), " ".join(r))),
        "stop": lambda s, q, p, *r: print(place_stop(s, int(q), float(p), " ".join(r))),
        "raise-stop": lambda s, p, *r: print(raise_stop(s, float(p), " ".join(r))),
        "cancel": lambda i, *r: print(cancel(i, " ".join(r))),
        "trail": lambda s_, q, p, *r: print(switch_to_trailing(s_, int(q), float(p), " ".join(r))),
        "exit": lambda s_, q, *r: print(exit_market(s_, int(q), " ".join(r))),
        "scale-out": lambda s_, q, p, *r: print(scale_out(s_, int(q), p, " ".join(r))),
        "scalp": lambda s_, q, tp, *r: print(json.dumps(scalp(s_, int(q), float(tp), " ".join(r)))),
        "limit-sell": lambda s_, q, p, *r: print(limit_sell(s_, int(q), float(p), " ".join(r),
                                                            extended=not regular_hours_now(),
                                                            tif="gtc" if regular_hours_now() else "gfd")),
        "auto-trail": lambda s_: print(auto_trail(s_)),
        "trailing": lambda s: print(json.dumps(open_trailing_orders(s), indent=2)),
        "order": lambda i: print(json.dumps(order_status(i), indent=2)),
        "quote": lambda s_: print(json.dumps(quote(s_))),
        "live-prices": lambda *s_: print(live_prices_md([x.upper() for x in s_] or None)),
        "vtrail-sell": lambda s_, q, *r: print(json.dumps(_vt().create("sell", s_, int(q), *_pct_reason(r)))),
        "vtrail-buy": lambda s_, q, *r: print(json.dumps(_vt().create("buy", s_, int(q), *_pct_reason(r)))),
        "vtrails": lambda: print(json.dumps(_vt().active(), indent=1)),
        "vtrail-cancel": lambda i, *r: print(json.dumps(_vt().cancel(i, " ".join(r)))),
        "open-orders": lambda: print(json.dumps(open_orders_brief(), indent=2)),
        "overnight-buy": lambda s_, q, *r: print(json.dumps(overnight_buy(s_, int(q), *_px_reason(r)))),
        "overnight-sell": lambda s_, q, *r: print(json.dumps(overnight_sell(s_, int(q), *_px_reason(r)))),
        "replace": lambda i, p, *r: print(json.dumps(replace_order(i, float(p), " ".join(r)))),
        "account": lambda: print(json.dumps(live_account(), indent=1)),
        "historicals": lambda s_, *r: print(json.dumps(historicals(s_, *r))),
        "earnings": lambda s_: print(json.dumps(earnings(s_), indent=1)),
        "fundamentals": lambda s_: print(json.dumps(fundamentals(s_), indent=1)),
    }
    global ALLOW_LOSS
    if "--user-approves-loss" in argv:
        if not sys.stdin.isatty():
            print("--user-approves-loss must be typed by the user in an interactive terminal", file=sys.stderr)
            return 2
        ALLOW_LOSS = True
        argv = [a for a in argv if a != "--user-approves-loss"]
    if not argv or argv[0] not in cmds:
        print("usage: python -m rh_individual.broker {" + "|".join(cmds) + "} ...")
        return 2
    try:
        cmds[argv[0]](*argv[1:])
    except GuardError as e:
        journal("BLOCKED", cmd=argv, error=str(e))
        print(f"BLOCKED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
