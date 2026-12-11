"""Spells the Fox writes from the user's own description, of any kind (the user's rule, 2026-12-10).

The user describes a spell in chat; the Fox turns it into a rule in this format, shows it back (`spells preview`),
and prepares it (`spells create`): a Yes/No card in the chat (dreadfox/confirmations.py). Only the user's Yes saves
it, in config.json custom_spells, with its own switch in Control → Spells. The Fox writes RULES, never code: the
code here is what runs them, and every order a spell places goes through the broker's guards (kill switch,
allowlist, wards, slots, sell scope, enchanted items' locked shares, the other custom guards) and the Oath of the
Iron Purse, like any other order.

Two kinds:
  guard   the broker refuses matching orders, or buys past a cap, while its conditions hold (checked at the order)
  action  the watcher acts by itself on every poll: on each target ticker whose conditions all hold it sells,
          places a trailing stop, raises the stop, buys, or tells the user (and may wake the Fox)

{"name": "...", "kind": "guard"|"action", "icon": "🔮", "why": "...",
 "tickers": [...], "sectors": [...]        (empty = every ticker)
 "tf": "1d"                                 the bars the strategy conditions read (1m 5m 10m 30m 1h 1d)
 "when": [conditions, ALL must hold]        (guards: optional; actions: at least one)
 guard:  "side": "buy"|"sell"|"both", "window_et": {"from": "HH:MM", "to": "HH:MM"} (optional),
         ONE of "refuse": true | "max_position_dollars": N | "max_position_pct": N (% of account value)
 action: "targets": "holdings" (default: every ticker held) | "watchlist" (every allowlisted ticker),
         "then": ONE of {"do": "sell", "pct": 1-100}
                        {"do": "trail", "pct": 1-100, "trail_pct": 0.3-30 | "auto"}   a trailing stop on those shares
                        {"do": "stop", "below_pct": 0.1-50}         stop at price x (1 - below_pct %), only ever raised
                        {"do": "buy", "dollars": N} | {"do": "buy", "pct_of_equity": N}
                        {"do": "alert", "wake": true|false}         a chat message (and wake the Fox to decide)
         "repeat": "daily" (default: at most once per ticker per day) | "position" (once until the holding is
                   sold and bought again) | "cooldown" with "cooldown_min": N,
         "max_per_day": N (orders this spell may place in a day, default 5),
         "hours": "regular" (default) | "extended" (also pre-market / after-hours, with limit orders)}

Conditions (in "when"):
  any strategy condition (recipes: compare / trend / named blocks such as rsi_below, pivot_bounce, fib_pullback,
    with an optional "tf"): judged on the last COMPLETED bar of its timeframe (a daily condition reads yesterday's
    bar until today's closes)
  {"block": "live_price", "op": "<"|">", "ind": {"ind": "pivot_r1", ...}, "scale": 1.0}   the live price against
    an indicator's latest value (on "tf")
  {"block": "position", "field": F, "op": "<"|">"|"<="|">=", "value": N}   F: gain_pct (since the average cost),
    day_change_pct (since yesterday's close), value (USD), weight_pct (% of account value), shares, price
  {"block": "account", "field": F, "op": ..., "value": N}   F: day_change_pct, cash_pct, invested_pct, equity
  {"block": "time", "from": "HH:MM", "to": "HH:MM", "days": ["mon", ...]}   Eastern time (either part optional)
  {"block": "fact", "key": "sentiment:{SYM}", "field": "score", "op": ">", "value": 0.5}   a shared fact a script
    spell published (dreadfox/facts.py); {SYM} = the ticker; no op = the fact just has to exist; op == / != too

A third kind, "script", is a Python tool the Fox writes (dreadfox/spell_scripts.py): it may use any outside API,
publish shared facts and ask the app for orders.
"""
import json
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from dreadfox import game

ET = ZoneInfo("America/New_York")
STATE_F = game.STATE / "spell_rules.json"
KINDS = ("guard", "action", "script")
ACTIONS = ("sell", "trail", "stop", "buy", "alert")
OPS = {"<": lambda a, b: a < b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}
POSITION_FIELDS = {"gain_pct": "gain since the average cost (%)", "day_change_pct": "change since yesterday's close (%)",
                   "value": "position value (USD)", "weight_pct": "weight in the account (%)", "shares": "shares held",
                   "price": "price"}
ACCOUNT_FIELDS = {"day_change_pct": "account value change today (%)", "cash_pct": "cash (% of account value)",
                  "invested_pct": "invested (% of account value)", "equity": "account value (USD)"}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RETRY_MIN = 30                      # an action the broker refused is tried again after this long
MAX_WHEN = 6


# ---------------- validation ----------------

def _hhmm(x) -> str:
    x = str(x or "").strip()
    h, _, m = x.partition(":")
    if not (h.isdigit() and m.isdigit() and 0 <= int(h) < 24 and 0 <= int(m) < 60):
        raise ValueError(f"times are HH:MM (ET), not {x!r}")
    return f"{int(h):02d}:{int(m):02d}"


def _number(v, what: str, lo: float = -1e12, hi: float = 1e12) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number")
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{what} must be between {lo:g} and {hi:g}")
    return v


def _op(c: dict) -> str:
    if c.get("op") not in OPS:
        raise ValueError(f"{c.get('block')}: op must be one of {', '.join(OPS)}")
    return c["op"]


def _cond(c, tf: str) -> dict:
    """One condition, checked and normalized."""
    from dreadfox import recipes
    if not isinstance(c, dict):
        raise ValueError("each condition is a JSON object with a \"block\"")
    b = c.get("block")
    if b == "time":
        out = {"block": "time"}
        if c.get("from") or c.get("to"):
            out["from"], out["to"] = _hhmm(c.get("from")), _hhmm(c.get("to"))
        if c.get("days"):
            days = [str(d).strip().lower()[:3] for d in c["days"]]
            if not days or any(d not in DAYS for d in days):
                raise ValueError(f"time: days are {', '.join(DAYS)}")
            out["days"] = sorted(set(days), key=DAYS.index)
        if len(out) == 1:
            raise ValueError("time: give from/to and/or days")
        return out
    if b in ("position", "account"):
        fields = POSITION_FIELDS if b == "position" else ACCOUNT_FIELDS
        if c.get("field") not in fields:
            raise ValueError(f"{b}: field must be one of {', '.join(fields)}")
        return {"block": b, "field": c["field"], "op": _op(c), "value": _number(c.get("value"), f"{b} value")}
    if b == "fact":
        from dreadfox import facts
        key = str(c.get("key", ""))
        facts.check_key(key.replace("{SYM}", "SYM"))
        out = {"block": "fact", "key": key}
        if c.get("field"):
            out["field"] = str(c["field"])[:60]
        if c.get("op") is None:
            return out                                   # the fact exists (and has not expired)
        out["op"] = c["op"] if c["op"] in ("==", "!=") else _op(c)
        v = c.get("value")
        out["value"] = v if isinstance(v, (str, bool)) and out["op"] in ("==", "!=") else _number(v, "fact value")
        return out
    if b == "live_price":
        if c.get("op") not in ("<", ">"):
            raise ValueError("live_price: op must be < or >")
        out = {"block": "live_price", "op": c["op"], "ind": recipes._ref(c.get("ind")),
               "tf": recipes._tf(c, tf) if c.get("tf") else tf}
        if c.get("scale") not in (None, 1, 1.0):
            out["scale"] = _number(c["scale"], "live_price scale", 0.01, 100)
        return out
    return recipes._cond(c, tf)                      # a strategy condition (validates its own blocks and settings)


def validate(p: dict) -> dict:
    """A spell as the user described it, checked in full and normalized (ValueError says what's wrong)."""
    from dreadfox import recipes
    if not isinstance(p, dict):
        raise ValueError("a spell is a JSON object (see the format: spells preview prints it on an error)")
    kind = p.get("kind", "guard")
    if kind not in KINDS:
        raise ValueError(f"kind: {' or '.join(KINDS)}")
    if kind == "script":                             # a Python tool (dreadfox/spell_scripts.py)
        from dreadfox import spell_scripts
        return spell_scripts.validate_script(p)
    name = str(p.get("name", "")).strip()
    if not 3 <= len(name) <= 80:
        raise ValueError("name: 3-80 characters")
    tf = p.get("tf", "1d")
    if tf not in recipes.TFS:
        raise ValueError(f"tf: one of {', '.join(recipes.TFS)}")
    out = {"name": name, "kind": kind, "enabled": bool(p.get("enabled", True)),
           "tickers": sorted({str(t).upper().strip() for t in p.get("tickers") or [] if str(t).strip()}),
           "sectors": sorted({str(t).strip() for t in p.get("sectors") or [] if str(t).strip()}),
           "why": str(p.get("why", "")).strip()[:600], "icon": str(p.get("icon") or "🔮")[:4]}
    when = p.get("when") or []
    if not isinstance(when, list) or len(when) > MAX_WHEN:
        raise ValueError(f"when: a list of at most {MAX_WHEN} conditions (all must hold)")
    if when:
        out["when"] = [_cond(c, tf) for c in when]
    if when or tf != "1d":
        out["tf"] = tf
    if kind == "guard":
        side = p.get("side", "buy")
        if side not in ("buy", "sell", "both"):
            raise ValueError("side: buy, sell or both")
        out["side"] = side
        if p.get("window_et"):
            w = p["window_et"]
            out["window_et"] = {"from": _hhmm(w.get("from")), "to": _hhmm(w.get("to"))}
        effects = [k for k in ("refuse", "max_position_dollars", "max_position_pct") if p.get(k) not in (None, False)]
        if len(effects) != 1:
            raise ValueError("a guard takes exactly one effect: refuse, max_position_dollars or max_position_pct")
        e = effects[0]
        if e == "refuse":
            out["refuse"] = True
        else:
            if side == "sell":
                raise ValueError("a position cap limits buys: use side buy")
            out[e] = _number(p[e], e, 0.01, 1e9 if e == "max_position_dollars" else 1000)
        return out
    # ---- action ----
    if not when:
        raise ValueError("an action spell needs at least one condition in \"when\" (what makes it act)")
    targets = p.get("targets", "holdings")
    if targets not in ("holdings", "watchlist"):
        raise ValueError("targets: holdings or watchlist")
    then = p.get("then")
    if not isinstance(then, dict) or then.get("do") not in ACTIONS:
        raise ValueError(f"then: one action, {{\"do\": {' | '.join(ACTIONS)}, ...}}")
    do = then["do"]
    act = {"do": do}
    if do in ("sell", "trail"):
        act["pct"] = _number(then.get("pct", 100), f"{do} pct", 1, 100)
    if do == "trail":
        tp = then.get("trail_pct", "auto")
        act["trail_pct"] = "auto" if str(tp).lower() == "auto" else _number(tp, "trail_pct", 0.3, 30)
    if do == "stop":
        act["below_pct"] = _number(then.get("below_pct"), "stop below_pct", 0.1, 50)
    if do == "buy":
        has = [k for k in ("dollars", "pct_of_equity") if then.get(k) is not None]
        if len(has) != 1:
            raise ValueError("buy: give dollars or pct_of_equity")
        act[has[0]] = _number(then[has[0]], has[0], 1 if has[0] == "dollars" else 0.1,
                              1e7 if has[0] == "dollars" else 100)
    if do == "alert":
        act["wake"] = bool(then.get("wake", False))
    if do in ("sell", "trail", "stop") and targets == "watchlist":
        raise ValueError(f"{do} works on holdings: use targets holdings")
    out.update({"targets": targets, "then": act})
    rep = p.get("repeat", "daily")
    if rep not in ("daily", "position", "cooldown"):
        raise ValueError("repeat: daily, position or cooldown")
    out["repeat"] = rep
    if rep == "cooldown":
        out["cooldown_min"] = int(_number(p.get("cooldown_min", 60), "cooldown_min", 1, 10080))
    out["max_per_day"] = int(_number(p.get("max_per_day", 5), "max_per_day", 1, 100))
    hours = p.get("hours", "regular")
    if hours not in ("regular", "extended"):
        raise ValueError("hours: regular or extended")
    out["hours"] = hours
    return out


# ---------------- plain words ----------------

def cond_words(c: dict) -> str:
    from dreadfox import recipes
    b = c["block"]
    if b == "time":
        w = []
        if c.get("from"):
            w.append(f"between {c['from']} and {c['to']} ET")
        if c.get("days"):
            w.append("on " + ", ".join(d.capitalize() for d in c["days"]))
        return " ".join(w)
    if b == "position":
        return f"the holding's {POSITION_FIELDS[c['field']]} {c['op']} {c['value']:g}"
    if b == "account":
        return f"the {ACCOUNT_FIELDS[c['field']]} {c['op']} {c['value']:g}"
    if b == "fact":
        k = c["key"] + (f".{c['field']}" if c.get("field") else "")
        return f"the shared fact {k} " + (f"{c['op']} {c['value']}" if c.get("op") else "exists")
    if b == "live_price":
        sc = f"{c['scale']:g} × " if c.get("scale") else ""
        return f"the live price {'is above' if c['op'] == '>' else 'is below'} {sc}{recipes._ref_words(c['ind'])} [{c['tf']}]"
    return recipes.cond_words(c) + (f" [{c['tf']}]" if c.get("tf") else "")


def _who(r: dict) -> str:
    who = ", ".join(r.get("tickers") or [])
    if r.get("sectors"):
        who = (who + "; " if who else "") + "sectors " + ", ".join(r["sectors"])
    return who


def describe(r: dict) -> str:
    if r.get("kind") == "script":
        from dreadfox import spell_scripts
        return spell_scripts.describe(r)
    when = r.get("when") or []
    tf = r.get("tf", "1d")
    cond = (" when " + " and ".join(cond_words(c) for c in when)
            + (f" (strategy conditions on {tf} bars)" if any(c["block"] not in ("time", "position", "account", "fact")
                                                            for c in when) else "")) if when else ""
    why = f" Why: {r['why']}" if r.get("why") else ""
    if r.get("kind", "guard") == "guard":
        who = _who(r) or "every ticker"
        side = {"buy": "buys", "sell": "sells", "both": "orders"}[r.get("side", "buy")]
        win = r.get("window_et")
        span = f" between {win['from']} and {win['to']} ET" if win else ""
        if r.get("max_position_dollars") is not None:
            eff = f"Buys that would take a position past ${float(r['max_position_dollars']):,.0f} are refused"
        elif r.get("max_position_pct") is not None:
            eff = f"Buys that would take a position past {float(r['max_position_pct']):g}% of account value are refused"
        else:
            eff = f"{side.capitalize()} are refused"
        return f"{eff} ({who}{span}){cond}." + why
    a = r["then"]
    scope = ("every ticker held" if r["targets"] == "holdings" else "every ticker on the watchlist")
    if _who(r):
        scope += f" among {_who(r)}"
    width = "ATR width" if a.get("trail_pct") == "auto" else f"{a.get('trail_pct', 0):g}%"
    do = {"sell": lambda: f"sell {a['pct']:g}% of the shares the Fox may sell",
          "trail": lambda: f"put a trailing stop ({width}) on {a['pct']:g}% of the shares the Fox may sell",
          "stop": lambda: f"raise the stop to {a['below_pct']:g}% under the price (stops only move up)",
          "buy": lambda: (f"buy {a['dollars']:,.0f} USD" if "dollars" in a else f"buy {a['pct_of_equity']:g}% of account value"),
          "alert": lambda: "tell you in chat" + (" and wake the Fox to decide" if a.get("wake") else "")}[a["do"]]()
    rep = {"daily": "at most once per ticker a day", "position": "once per holding (again after it is sold and "
           "bought back)", "cooldown": f"at most every {r.get('cooldown_min', 60)} minutes per ticker"}[r["repeat"]]
    hrs = "regular hours" if r["hours"] == "regular" else "regular and extended hours"
    return (f"On {scope}{cond}: {do} ({rep}, {r['max_per_day']} orders a day at most, {hrs}). Every order passes "
            f"the broker's guards and the Oath." + why)


# ---------------- evaluation ----------------

class Ctx:
    """What conditions read: live prices, holdings, the account, bars (fetched once per tick)."""

    def __init__(self, now=None, quotes=None, positions=None, account=None, price_fn=None):
        self.now = now or datetime.now(timezone.utc)
        self.quotes = quotes or {}
        self.positions = positions or {}
        self._account = account
        self.price_fn = price_fn
        self._bars, self._fresh = {}, {}

    def price(self, sym: str):
        q = self.quotes.get(sym)
        if q and q.get("price"):
            return float(q["price"])
        return float(self.price_fn(sym)) if self.price_fn else None

    def account(self) -> dict:
        if self._account is None:
            self._account = account_now()
        return self._account

    def data(self, sym: str, tfs: set) -> dict:
        """{tf: completed bars}: the archive plus Robinhood's latest window (as the enchanted items read them)."""
        from dreadfox import bars, recipes
        ts = self.now.timestamp()
        out = {}
        for tf in tfs:
            k = (sym, tf)
            if k not in self._bars:
                try:
                    bars.ensure(sym)
                except Exception:
                    pass
                arch = {b["date"]: b for b in bars.load(sym, tf)}
                if tf != "1d":
                    try:
                        rows = bars.fetch([sym], tf).get(sym, [])
                    except Exception:
                        rows = []
                    for r_ in rows:
                        arch[r_[0]] = {"date": r_[0], "open": r_[1], "high": r_[2], "low": r_[3], "close": r_[4],
                                       "volume": r_[5]}
                self._bars[k] = [arch[d] for d in sorted(arch) if recipes._epoch(d, tf) <= ts]
            out[tf] = self._bars[k]
        return out


def account_now() -> dict:
    """Account value, cash and invested from the app's latest snapshot; today's start from the wards."""
    a = json.loads((game.STATE / "account.json").read_text())
    inv = sum(float(p["qty"]) * float(p["price"]) for p in a.get("positions", []))
    eq = float(a["cash"]) + inv
    try:
        w = json.loads((game.STATE / "wards.json").read_text())
        start = float(w.get("day_start_equity") or eq) if w.get("day") == datetime.now(ET).date().isoformat() else eq
    except (OSError, ValueError):
        start = eq
    return {"equity": eq, "cash": float(a["cash"]), "invested": inv, "day_start": start}


def _fact(c: dict, sym: str, ctx: Ctx):
    """A position / account fact's value, or None when it can't be known (the condition then doesn't hold)."""
    if c["block"] == "account":
        a = ctx.account()
        eq = a["equity"]
        if c["field"] == "equity":
            return eq
        if eq <= 0:
            return None
        return {"day_change_pct": (eq / a["day_start"] - 1) * 100 if a["day_start"] > 0 else None,
                "cash_pct": a["cash"] / eq * 100, "invested_pct": a["invested"] / eq * 100}[c["field"]]
    px = ctx.price(sym)
    pos = ctx.positions.get(sym) or {}
    qty = float(pos.get("qty") or 0)
    f = c["field"]
    if f == "shares":
        return qty
    if px is None:
        return None
    if f == "price":
        return px
    if f == "value":
        return qty * px
    if f == "day_change_pct":
        pc = (ctx.quotes.get(sym) or {}).get("prev_close")
        return (px / pc - 1) * 100 if pc else None
    if f == "gain_pct":
        ac = float(pos.get("avg_cost") or 0)
        return (px / ac - 1) * 100 if qty and ac else None
    eq = ctx.account()["equity"]                                        # weight_pct
    return qty * px / eq * 100 if eq > 0 else None


def _shared(c: dict, sym: str, now) -> bool:
    """A "fact" condition: what a script spell published (key with {SYM} = this ticker)."""
    from dreadfox import facts
    v = facts.get(c["key"].replace("{SYM}", sym), now)
    if v is None:
        return False
    if c.get("field"):
        for part in c["field"].split("."):
            v = v.get(part) if isinstance(v, dict) else None
        if v is None:
            return False
    if not c.get("op"):
        return True
    if c["op"] in ("==", "!="):
        return (v == c["value"]) == (c["op"] == "==")
    try:
        return OPS[c["op"]](float(v), c["value"])
    except (TypeError, ValueError):
        return False


def _time_ok(c: dict, now) -> bool:
    t = now.astimezone(ET)
    if c.get("days") and DAYS[t.weekday()] not in c["days"]:
        return False
    if c.get("from"):
        hm = t.strftime("%H:%M")
        f, to = c["from"], c["to"]
        return f <= hm < to if f <= to else (hm >= f or hm < to)
    return True


def holds(r: dict, sym: str, ctx: Ctx) -> bool:
    """Every condition of spell r holds for sym now (cheap facts first, strategy conditions last)."""
    from dreadfox import recipes
    when = r.get("when") or []
    tf = r.get("tf", "1d")
    strat = []
    for c in when:
        b = c["block"]
        if b == "time":
            if not _time_ok(c, ctx.now):
                return False
        elif b in ("position", "account"):
            v = _fact(c, sym, ctx)
            if v is None or not OPS[c["op"]](v, c["value"]):
                return False
        elif b == "fact":
            if not _shared(c, sym, ctx.now):
                return False
        else:
            strat.append(c)
    if not strat:
        return True
    tfs = {tf}
    for c in strat:
        tfs |= {c["tf"]} if c["block"] == "live_price" else recipes._all_tfs(c, tf)
    data = ctx.data(sym, tfs)
    if len(data.get(tf) or []) < 30:
        return False                                                    # too little history to judge
    ms = recipes.Multi(data, tf)
    i = len(ms.b.bars) - 1
    for c in strat:
        if c["block"] == "live_price":
            px = ctx.price(sym)
            S = ms.S.get(c["tf"])
            if px is None or S is None or not S.bars:
                return False
            v = S.ind(c["ind"])[-1]
            if v is None:
                return False
            v *= c.get("scale", 1.0)
            if not (px > v if c["op"] == ">" else px < v):
                return False
        elif not ms.check(c, i):
            return False
    return True


def guard_holds(r: dict, sym: str, price: float, held_qty, equity, now=None) -> bool:
    """A guard spell's conditions at an order (the broker's guard asks; an error there holds the order)."""
    if not r.get("when"):
        return True
    q = float(held_qty() if callable(held_qty) else held_qty or 0)

    def acct():
        a = account_now()
        if equity is not None:
            a["equity"] = float(equity() if callable(equity) else equity)
        return a
    ctx = Ctx(now=now, quotes={sym: {"price": price}}, positions={sym: {"qty": q}} if q else {})
    ctx._account = None
    ctx.account = acct
    if any(c["block"] == "position" and c["field"] in ("gain_pct", "day_change_pct") for c in r["when"]):
        from rh_individual import broker
        ctx.positions[sym] = {"qty": q, "avg_cost": broker.avg_cost(sym) or 0}
        if any(c.get("field") == "day_change_pct" for c in r["when"]):
            ctx.quotes[sym]["prev_close"] = _prev_close(sym)
    return holds(r, sym, ctx)


def _prev_close(sym: str):
    try:
        from rh_individual import broker
        q = broker.rh.get_quotes([sym])[0]
        return float(q.get("adjusted_previous_close") or 0) or None
    except Exception:
        return None


# ---------------- the watcher runs action spells ----------------

def _load() -> dict:
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def _save(st: dict) -> None:
    STATE_F.write_text(json.dumps(st, indent=1))


def _targets(r: dict, positions: dict, watchlist: list, c: dict) -> list:
    syms = sorted(positions) if r["targets"] == "holdings" else sorted({s.upper() for s in watchlist})
    if r.get("tickers"):
        syms = [s for s in syms if s in r["tickers"]]
    if r.get("sectors"):
        syms = [s for s in syms if game.asset_info(s, c)["sector"] in r["sectors"]]
    return syms


def _may_fire(r: dict, mem: dict, now, held: bool) -> bool:
    if mem.get("retry_after") and now.isoformat() < mem["retry_after"]:
        return False
    rep = r["repeat"]
    if rep == "position":
        return not mem.get("fired_position")
    last = mem.get("last")
    if not last:
        return True
    if rep == "daily":
        return datetime.fromisoformat(last).astimezone(ET).date() != now.astimezone(ET).date()
    return now - datetime.fromisoformat(last) >= timedelta(minutes=r.get("cooldown_min", 60))


def _sellable(broker, sym: str, held: float) -> int:
    lim = broker.limits()
    s = held if lim.get("sell_scope", "fox_only") == "any" else min(held, float(broker.fox_holdings().get(sym, 0)))
    return int(max(0.0, s - float(broker.item_locked().get(sym, 0))))


def _act(broker, r: dict, sid: str, sym: str, ctx: Ctx, ph: str) -> str:
    """Do the spell's action on sym; returns what was done (GuardError / errors propagate)."""
    a, why = r["then"], f"spell {r['name']} ({sid})"
    px = ctx.price(sym)
    if a["do"] == "alert":
        return "alerted"
    if a["do"] == "buy":
        if not px:
            raise ValueError("no price")
        dollars = a["dollars"] if "dollars" in a else ctx.account()["equity"] * a["pct_of_equity"] / 100
        qty = int(dollars // px)
        if qty < 1:
            raise ValueError(f"{dollars:,.0f} USD buys no whole share at {px:.2f}")
        if ph == "regular":
            broker.buy_market(sym, qty, why)
        else:
            res = broker.session_order("buy", sym, qty, why)
            qty = int(float(res.get("filled") or 0))
        return f"bought {qty} {sym}"
    held = float((ctx.positions.get(sym) or {}).get("qty") or 0)
    n = _sellable(broker, sym, held)
    if a["do"] == "stop":
        stop = round(px * (1 - a["below_pct"] / 100), 2)
        if broker.open_trailing_orders(sym):
            return "skipped: already under a trailing stop"
        old = broker.open_stop_orders(sym)
        if old:
            if stop <= max(float(o["stop_price"]) for o in old):
                return "skipped: the stop is already higher"
            broker.raise_stop(sym, stop, why)
            return f"raised the {sym} stop to {stop}"
        if n < 1:
            raise ValueError("no shares the Fox may sell")
        broker.place_stop(sym, n, stop, why)
        return f"placed a stop at {stop} on {n} {sym}"
    qty = int(math.floor(n * a["pct"] / 100 + 1e-9))
    if qty < 1:
        raise ValueError(f"no shares the Fox may sell ({n} sellable)")
    if a["do"] == "trail":
        if broker.open_trailing_orders(sym):
            return "skipped: already under a trailing stop"
        tp = broker.auto_trail(sym) if a["trail_pct"] == "auto" else a["trail_pct"]
        broker.switch_to_trailing(sym, qty, tp, why)
        return f"trailing stop {tp:g}% on {qty} {sym}"
    if ph == "regular":                                                  # sell
        broker.exit_market(sym, qty, why)
    else:
        res = broker.session_order("sell", sym, qty, why)
        qty = int(float(res.get("filled") or 0))
    return f"sold {qty} {sym}"


def action_spells(c: dict | None = None) -> dict:
    cs = (c or game.cfg()).get("custom_spells") or {}
    return {k: r for k, r in cs.items() if r.get("kind") == "action" and r.get("enabled", True)}


def tick(broker, positions: dict, quotes: dict, log=print, now=None, watchlist=None) -> list:
    """One watcher poll: run every action spell that is on. Returns the triggers that wake the Fox."""
    from dreadfox import recipes
    c = game.cfg()
    spells_ = action_spells(c)
    if not spells_:
        return []
    now = now or datetime.now(timezone.utc)
    ph = recipes.phase_of(now)
    if ph == "closed":
        return []
    if watchlist is None:
        watchlist = broker.limits().get("allowlist", [])
    st = _load()
    today = now.astimezone(ET).date().isoformat()
    ctx = Ctx(now=now, quotes=quotes, positions=positions, price_fn=getattr(broker, "price", None))
    wake = []
    for sid, r in spells_.items():
        if ph != "regular" and (r.get("hours") != "extended" or r["then"]["do"] in ("stop",)):
            continue
        sp = st.setdefault(sid, {})
        if sp.get("day") != today:
            sp.update({"day": today, "orders": 0})
        mem_all = sp.setdefault("tickers", {})
        for sym in list(mem_all):                                        # sold: a "position" spell may fire again
            if sym not in positions and r["targets"] == "holdings":
                mem_all[sym].pop("fired_position", None)
        for sym in _targets(r, positions, watchlist, c):
            mem = mem_all.setdefault(sym, {})
            if not _may_fire(r, mem, now, sym in positions):
                continue
            if r["then"]["do"] != "alert" and sp["orders"] >= r["max_per_day"]:
                break
            try:
                if not holds(r, sym, ctx):
                    continue
            except Exception as e:
                log(f"spell {sid} {sym}: conditions could not be checked: {type(e).__name__}: {e}")
                continue
            try:
                done = _act(broker, r, sid, sym, ctx, ph)
            except Exception as e:
                mem["retry_after"] = (now + timedelta(minutes=RETRY_MIN)).isoformat()
                log(f"spell {sid} {sym}: {r['then']['do']} not done: {e}")
                game.append("spell_refused", spell=sid, symbol=sym, action=r["then"]["do"], error=str(e)[:300])
                continue
            mem.pop("retry_after", None)
            mem["last"] = now.isoformat()
            if r["repeat"] == "position":
                mem["fired_position"] = True
            if done.startswith("skipped"):
                continue
            if r["then"]["do"] != "alert":
                sp["orders"] += 1
            game.append("spell_fired", spell=sid, name=r["name"], symbol=sym, action=r["then"]["do"], done=done)
            log(f"spell {sid} {sym}: {done}")
            try:
                from dreadfox import chat
                chat.append("fox", f"{r.get('icon') or '🔮'} Spell {r['name']} ({sid}) on {sym}: "
                                   + ("its conditions hold now" if done == "alerted" else done)
                                   + f". ({describe(r)})", note=True)
            except Exception:
                pass
            if r["then"]["do"] == "alert" and r["then"].get("wake"):
                wake.append({"kind": "spell", "symbol": sym,
                             "detail": f"spell {r['name']} ({sid}): its conditions hold on {sym}. {describe(r)}"})
    _save(st)
    return wake


# ---------------- preview: what a spell would do, before the user's Yes ----------------

def preview(p: dict, broker=None, now=None) -> str:
    """The spell in plain words, the tickers it covers now, whether its conditions hold on each, and how often its
    strategy conditions held on recent bars (so the user sees what the Yes means)."""
    from dreadfox import recipes
    r = validate(p)
    lines = [f"{r['icon']} {r['name']} ({r['kind']}): {describe(r)}"]
    c = game.cfg()
    positions, quotes = {}, {}
    if broker is not None:
        try:
            broker.login()
            for s, q in (broker.positions() or {}).items():
                positions[s] = {"qty": float(q), "avg_cost": broker.avg_cost(s) or 0}
        except Exception as e:
            lines.append(f"(holdings unavailable: {e})")
    if r["kind"] == "action":
        wl = broker.limits().get("allowlist", []) if broker is not None else []
        syms = _targets(r, positions, wl, c)
    else:
        syms = r.get("tickers") or sorted(positions)
    if not syms:
        lines.append("It covers no ticker right now.")
        return "\n".join(lines)
    lines.append(f"Covers now: {', '.join(syms[:30])}" + (" ..." if len(syms) > 30 else ""))
    ctx = Ctx(now=now, quotes=quotes, positions=positions,
              price_fn=(lambda s: broker.price(s)) if broker is not None else None)
    tf = r.get("tf", "1d")
    strat = [x for x in r.get("when") or [] if x["block"] not in ("time", "position", "account", "live_price", "fact")]
    for s in syms[:12]:
        try:
            now_ok = holds(r, s, ctx) if r.get("when") else True
        except Exception as e:
            lines.append(f"- {s}: can't check now ({type(e).__name__}: {e})")
            continue
        hist = ""
        if strat:
            tfs = {tf}
            for x in strat:
                tfs |= recipes._all_tfs(x, tf)
            data = ctx.data(s, tfs)
            if len(data.get(tf) or []) >= 30:
                ms = recipes.Multi(data, tf)
                n = len(ms.b.bars)
                lo = max(0, n - 200)
                hits = [i for i in range(lo, n) if all(ms.check(x, i) for x in strat)]
                hist = (f"; its strategy conditions held on {len(hits)} of the last {n - lo} {tf} bars"
                        + (f" (last {ms.b.bars[hits[-1]]['date'][:16]})" if hits else ""))
        lines.append(f"- {s}: {'HOLDS now' if now_ok else 'not now'}{hist}")
    return "\n".join(lines)
