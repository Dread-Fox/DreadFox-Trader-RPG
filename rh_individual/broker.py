"""Order module for the individual Robinhood account, via robin_stocks.

Every write goes through _guard(): kill switch, ticker allowlist, per-order
dollar cap, open-position cap, and a pinned account number. With "live": false
in limits.json (the default) orders are journaled, never sent.

Credentials come from the environment only, never from files in this repo:
  RH_USERNAME, RH_PASSWORD, and optionally RH_TOTP_SECRET (authenticator seed).
"""
import json
import os
import sys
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

def price(symbol: str) -> float:
    login()
    return float(rh.get_latest_price(symbol, includeExtendedHours=False)[0])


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
        notional = qty * ref_price
        if notional > lim["max_dollars_per_order"]:
            raise GuardError(f"order ${notional:.2f} exceeds cap ${lim['max_dollars_per_order']}")
        slot = (lim.get("asset_slots") or {}).get(symbol)
        sl = (lim.get("slots") or {}).get(slot or "", {})
        if symbol not in positions() and sl.get("full"):
            raise GuardError(f"encumbered: {slot} slots {sl.get('used')}/{sl.get('cap')} are full "
                             f"({', '.join(sl.get('items', []))}); free one before equipping {symbol}")
    if side == "sell":
        held = positions().get(symbol, 0)
        if lim.get("sell_scope", "fox_only") == "any":
            sellable = held                       # user allowed the Fox to manage all shares
        else:
            sellable = min(held, fox_holdings().get(symbol, 0))
        if qty > sellable:
            raise GuardError(f"sell {qty} {symbol} refused: sellable {sellable} "
                             f"(account holds {held}, sell_scope={lim.get('sell_scope', 'fox_only')})")
    return lim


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
    login()
    px = price(symbol)
    _guard(symbol, "buy", qty, px)
    desc = {"action": "buy_market", "symbol": symbol.upper(), "qty": qty, "ref_price": px, "reason": reason}
    return _send(rh.order_buy_market, desc, symbol.upper(), qty, timeInForce="gfd")


def place_stop(symbol: str, qty: int, stop_price: float, reason: str = ""):
    login()
    px = price(symbol)
    _guard(symbol, "sell", qty, px)
    if stop_price >= px:
        raise GuardError(f"stop {stop_price} must be below current price {px}")
    _oath(symbol, stop_price, "stop")
    desc = {"action": "place_stop", "symbol": symbol.upper(), "qty": qty,
            "stop_price": round(stop_price, 2), "ref_price": px, "reason": reason}
    return _send(rh.order_sell_stop_loss, desc, symbol.upper(), qty, round(stop_price, 2), timeInForce="gtc")


def raise_stop(symbol: str, new_stop: float, reason: str = ""):
    """Move an existing stop UP only: cancel the old one, place the new one."""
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


def place_trailing_stop(symbol: str, qty: int, trail_pct: float, reason: str = ""):
    """Robinhood-native trailing stop (follows the price up continuously, never down)."""
    from robin_stocks.robinhood import orders as rh_orders
    login()
    px = price(symbol)
    _guard(symbol, "sell", qty, px)
    _oath(symbol, px * (1 - trail_pct / 100), f"trailing stop {trail_pct}% (could fill)")
    desc = {"action": "place_trailing_stop", "symbol": symbol.upper(), "qty": qty,
            "trail_pct": trail_pct, "ref_price": px, "reason": reason}
    return _send(lambda *a, account_number=None, **k: rh_orders.order_trailing_stop(
                     symbol.upper(), qty, "sell", trail_pct, trailType="percentage",
                     account_number=account_number, timeInForce="gtc"), desc)


def switch_to_trailing(symbol: str, qty: int, trail_pct: float, reason: str = ""):
    """+goal reached: replace the fixed stop with a native trailing stop."""
    login()
    if not limits().get("live", False):
        journal("DRY_RUN", action="switch_to_trailing", symbol=symbol.upper(), qty=qty, trail_pct=trail_pct)
        return {"dry_run": True}
    _oath(symbol, price(symbol) * (1 - trail_pct / 100), f"trailing stop {trail_pct}% (could fill)")
    _cancel_stops(symbol.upper())
    return place_trailing_stop(symbol, qty, trail_pct, reason)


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
    re-placed at its old price on the remaining whole shares (shares can't sit in two sell orders)."""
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
    res = place_trailing_stop(symbol, qty, trail_pct, reason)
    rest = held - in_trailing - qty
    if old_stop and rest >= 1 and old_stop < px:
        place_stop(symbol, rest, old_stop, f"re-placed on the {rest} shares kept after scale-out")
    return res


def limit_sell(symbol: str, qty: int, limit_price: float, reason: str = "", extended: bool = False,
               tif: str = "gtc"):
    """Limit sell (take-profit / Twilight Exit). The Oath allows it only at or above average cost.
    extended=True lets it fill in pre/after-hours (use tif='gfd')."""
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


# ---------- CLI ----------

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
        "limit-sell": lambda s_, q, p, *r: print(limit_sell(s_, int(q), float(p), " ".join(r))),
        "auto-trail": lambda s_: print(auto_trail(s_)),
        "trailing": lambda s: print(json.dumps(open_trailing_orders(s), indent=2)),
        "order": lambda i: print(json.dumps(order_status(i), indent=2)),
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
