"""Gadget recipes: strategies built from fixed building blocks (no model-written code ever runs).

A recipe is JSON:
  {"name": "Warp Axe of Chaos", "kind": "item", "lore": "...", "idea": "...",
   "tf": "10m",                                  # the bars it trades on: 1m 5m 10m 30m 1h 1d
   "entry": [{"block": "compare", "left": {"ind": "rsi", "period": 2}, "op": "<", "right": 10},
             {"block": "compare", "tf": "1d", "left": {"ind": "close"}, "op": ">",
              "right": {"ind": "ema", "period": 50}},
             {"block": "trend", "ind": {"ind": "obv_ema", "period": 20}, "dir": "rising", "bars": 3}],
   "exit":  {"stop_pct": 0, "atr_stop": 0, "target_pct": 2, "trail_pct": 0, "trail_after_pct": 0,
             "time_stop_bars": 12, "flat_eod": false, "exit_on": [...]}}

Conditions: "compare" (left <, >, crosses_above, crosses_below right; right = a number or another
indicator, optionally with "scale"), "trend" (an indicator rising/falling over n bars), or the older
named blocks below. A condition may read a coarser timeframe ("tf": "1d" on a 10m recipe); it then
only sees bars of that timeframe that have fully closed (no look-ahead).
Entry: every condition true at a bar's close; the buy fills at the next bar's open. Exits: price levels
(stop / ATR stop / target / trailing) inside a bar, exit_on / time stop at the close (sold at the next
open), flat_eod = sell at the session's last close. Under the Oath nothing is sold below cost.
"""
import bisect
import hashlib
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from dreadfox import indicators as ind
from dreadfox import ta

TFS = ["1m", "5m", "10m", "30m", "1h", "1d"]
TF_MIN = {"1m": 1, "5m": 5, "10m": 10, "30m": 30, "1h": 60, "1d": 390}
OPS = ("<", ">", "crosses_above", "crosses_below")

# block: (description, {param: (min, max, default, type)})
BLOCKS = {
    "dip_from_high": ("close is min_pct..max_pct % below the highest high of the last `lookback` days",
                      {"lookback": (5, 120, 20, int), "min_pct": (1, 40, 5, float), "max_pct": (1, 60, 25, float)}),
    "close_above_prior_high": ("close above yesterday's high (a bounce)", {}),
    "breakout_high": ("close above the highest high of the previous `lookback` days", {"lookback": (5, 250, 20, int)}),
    "breakdown_low": ("close below the lowest low of the previous `lookback` days", {"lookback": (5, 250, 20, int)}),
    "rsi_below": ("RSI(period) below level", {"period": (2, 30, 14, int), "level": (1, 99, 30, float)}),
    "rsi_above": ("RSI(period) above level", {"period": (2, 30, 14, int), "level": (1, 99, 70, float)}),
    "ema_cross_up": ("EMA(fast) crosses above EMA(slow) today", {"fast": (2, 100, 10, int), "slow": (3, 250, 30, int)}),
    "ema_cross_down": ("EMA(fast) crosses below EMA(slow) today", {"fast": (2, 100, 10, int), "slow": (3, 250, 30, int)}),
    "price_above_ema": ("close above EMA(period)", {"period": (2, 250, 50, int)}),
    "price_below_ema": ("close below EMA(period)", {"period": (2, 250, 50, int)}),
    "ema_rising": ("EMA(period) higher than `days` days ago", {"period": (2, 250, 50, int), "days": (1, 20, 5, int)}),
    "pullback_to_ema": ("low touched within within_pct % of EMA(period) and close held above it",
                        {"period": (5, 100, 20, int), "within_pct": (0, 5, 1, float)}),
    "macd_cross_up": ("MACD histogram turns positive today", {}),
    "macd_cross_down": ("MACD histogram turns negative today", {}),
    "adx_above": ("ADX(period) above level (strong trend)", {"period": (7, 30, 14, int), "level": (10, 50, 25, float)}),
    "adx_below": ("ADX(period) below level (no trend)", {"period": (7, 30, 14, int), "level": (10, 50, 20, float)}),
    "supertrend_up": ("Supertrend(period, mult) in an uptrend", {"period": (5, 30, 10, int), "mult": (1, 5, 3, float)}),
    "supertrend_down": ("Supertrend(period, mult) in a downtrend", {"period": (5, 30, 10, int), "mult": (1, 5, 3, float)}),
    "volume_surge": ("volume above mult x its `lookback`-day average", {"lookback": (5, 60, 20, int), "mult": (1, 5, 1.5, float)}),
    "gap_down": ("opened at least min_pct % below yesterday's close", {"min_pct": (0.5, 15, 2, float)}),
    "gap_up": ("opened at least min_pct % above yesterday's close", {"min_pct": (0.5, 15, 2, float)}),
    "down_days": ("`days` lower closes in a row", {"days": (2, 8, 3, int)}),
    "up_days": ("`days` higher closes in a row", {"days": (2, 8, 3, int)}),
    "atr_pct_between": ("ATR(14) is between min and max % of price", {"min": (0, 20, 1, float), "max": (0.5, 30, 6, float)}),
    "return_over": ("return over the last `days` days at least min_pct %", {"days": (1, 250, 20, int), "min_pct": (-50, 200, 0, float)}),
    "return_under": ("return over the last `days` days at most max_pct %", {"days": (1, 250, 20, int), "max_pct": (-80, 100, 0, float)}),
    "inside_day": ("today's range inside yesterday's", {}),
    # the Fox's own setups (Fox Classic), exactly as the scanner finds them
    "fox_dip": ("Fox dip-bounce: close dip_pct % below the 20-day high and above yesterday's high",
                {"dip_pct": (1, 30, 5, float)}),
    "fox_breakout": ("Fox breakout: close above the previous `lookback`-day high, Supertrend up, volume >= volume_mult x avg",
                     {"lookback": (5, 120, 20, int), "volume_mult": (1, 4, 1.5, float)}),
    "fox_pullback": ("Fox trend pullback: uptrend, low touched the 20-day EMA (+touch_pct %), closed above it and up",
                     {"touch_pct": (0, 5, 1.0, float)}),
    "fox_reversal": ("Fox reversal: sold off, RSI turned up from oversold, a higher low, back above the 10-day EMA",
                     {"selloff60": (-60, -3, -15, float), "selloff20": (-40, -2, -8, float),
                      "oversold": (10, 50, 35, float), "look": (3, 30, 10, int), "turn": (1, 20, 5, float)}),
}
EXIT = {"stop_pct": (0, 30, 0, float), "atr_stop": (0, 10, 0, float), "target_pct": (0, 100, 0, float),
        "trail_pct": (0, 30, 0, float), "trail_after_pct": (0, 50, 0, float), "time_stop_bars": (0, 500, 0, int)}
# Hunter's Patience exit (Fox Classic): once the best gain >= act_atr x ATR%, trail at peak - k x ATR with k by
# trend; never below the Oath floor; the time stop is skipped while the trend is up (protect_uptrend)
PATIENCE = {"act_atr": (0.2, 5, 1.0, float), "k_strong": (0.5, 8, 3.0, float), "k_up": (0.5, 8, 2.5, float),
            "k_weak": (0.3, 6, 1.5, float), "k_down": (0.2, 5, 1.0, float)}
MAX_ENTRY, MAX_EXIT_ON = 9, 3
# optional behaviours (0 / absent = off; stored only when on, so older recipes keep their ids)
BEHAVIOR = {"min_hold_bars": (0, 500, 0, int), "cooldown_bars": (0, 500, 0, int),
            # scaling in: up to max_layers buys per position, each 1/max_layers of the full size; a new layer needs a
            # FRESH buy signal (off at the previous decision bar), layer_gap_bars since the last buy, and, if set,
            # a price at least add_below_pct % under the last buy
            "max_layers": (1, 5, 1, int), "layer_gap_bars": (0, 500, 0, int), "add_below_pct": (0, 50, 0, float)}
LOGIC = ("any", "all", "not", "within", "held_for")      # blocks that combine other blocks (nest up to 3 deep)
MAX_DEPTH = 3
MAX_TFS, MAX_PER_TF = 3, 6          # a strategy reads at most 3 timeframes, each with up to 6 entry rules


def catalog() -> str:
    """The building blocks as text, for the Warden's prompt."""
    lines = ["Indicators (for compare / trend; params with ranges):"]
    for k, (ps, kind, _) in ta.IND.items():
        lines.append(f"- {k} [{kind}]" + (" " + ", ".join(f"{n} {lo}..{hi}" for n, (lo, hi, _, _) in ps.items()) if ps else ""))
    lines.append("compare: {block: compare, tf?, left: {ind,...}, op: < > crosses_above crosses_below, "
                 "right: number | {ind,..., scale?}}; trend: {block: trend, tf?, ind: {...}, dir: rising|falling, bars}")
    lines.append("Named conditions:")
    for k, (d, ps) in BLOCKS.items():
        p = ", ".join(f"{n} {lo}..{hi} (default {df})" for n, (lo, hi, df, _) in ps.items())
        lines.append(f"- {k}: {d}" + (f" [{p}]" if p else ""))
    lines.append("Exit levels (0 = off): " + ", ".join(f"{n} {lo}..{hi}" for n, (lo, hi, _, _) in EXIT.items()))
    lines.append("trail_pct starts once the position is up trail_after_pct; atr_stop = multiples of ATR(14) "
                 "below the entry. At most %d entry blocks and %d exit_on blocks." % (MAX_ENTRY, MAX_EXIT_ON))
    lines.append("Logic (combine any blocks, nest up to %d deep): any {of: [..]} = at least one holds; all {of: [..]} = "
                 "every one holds; not {of: block} = it does NOT hold; within {bars: N, of: block} = it held at least once "
                 "in the last N bars (this one included); held_for {bars: N, of: block} = it held on every one of the "
                 "last N bars." % MAX_DEPTH)
    lines.append("Sell rules (exit_on, any one fires a sell at the next open; at most %d): any block, all {of:[..]} "
                 "for 'sell only when A and B hold at the same bar', or armed {arm: [..], then: [..]} = a precondition: "
                 "once every arm block has held at a bar's close since the buy, sell when every then block holds (at "
                 "that bar or later; it stays armed)." % MAX_EXIT_ON)
    lines.append("trend takes an optional min_slope: the average change per bar over `bars` must be at least this "
                 "(rising) or at most minus this (falling); 0 = any change.")
    lines.append("Behaviours (exit fields, 0 = off): min_hold_bars = sell rules (exit_on) and the time stop wait this "
                 "many bars after the buy; cooldown_bars = after a sell, no new buy for this many bars.")
    lines.append("Scaling in (exit fields): max_layers 2..5 = keep buying on each NEW buy signal while the position "
                 "is open (a signal that was off at the previous bar), up to this many buys, each 1/max_layers of the "
                 "full size; layer_gap_bars = at least this many bars between buys; add_below_pct = only add when the "
                 "price is at least this % under the last buy. Targets, trails and the Oath floor use the average "
                 "cost; the trailing stop works as if the dip buys had not happened: it keeps the peak since the first buy and switches on from the first buy's price (a dip buy neither restarts it nor switches it on); any sell sells every layer.")
    lines.append("Trading hours: \"hours\": \"24h\" = the strategy also trades pre-market (7:00-9:30 ET) and after-hours "
                 "(16:00-20:00), and the overnight market on tickers that have it, with limit orders (as far as the "
                 "items' trading-hours setting allows); absent = regular hours only. Intraday only. Tests and breeding "
                 "try both when you don't say; the outside-hours version wins only if it is at least as good on the "
                 "whole history AND out of sample.")
    lines.append("Timeframes: ANY block can carry tf (the recipe's tf or coarser; at most %d timeframes per recipe). "
                 "The rules on each timeframe form that timeframe's vote; by default every timeframe must agree. "
                 "\"agree\": 2 on a 3-timeframe recipe buys when any 2 of the 3 timeframes agree." % MAX_TFS)
    return "\n".join(lines)


def _num(v, lo, hi, typ):
    v = typ(float(v))
    return max(typ(lo), min(typ(hi), v))


def _ref(r) -> dict:
    if not isinstance(r, dict) or r.get("ind") not in ta.IND:
        raise ValueError(f"unknown indicator {r.get('ind') if isinstance(r, dict) else r!r}")
    ps = ta.IND[r["ind"]][0]
    extra = set(r) - set(ps) - {"ind", "scale"}
    if extra:
        raise ValueError(f"{r['ind']}: unknown parameter(s) {sorted(extra)}")
    out = {"ind": r["ind"]}
    for n, (lo, hi, df, typ) in ps.items():
        out[n] = _num(r.get(n, df), lo, hi, typ)
    if "scale" in r and float(r["scale"]) != 1:
        out["scale"] = _num(r["scale"], 0.5, 2.0, float)
    return out


def _tf(c: dict, base: str):
    tf = c.get("tf") or base
    if tf not in TFS:
        raise ValueError(f"unknown timeframe {tf}")
    if TFS.index(tf) < TFS.index(base):
        raise ValueError(f"a {base} recipe cannot read finer {tf} bars")
    return tf


def children(c: dict) -> list:
    """The blocks inside a logic or armed block."""
    b = c.get("block")
    if b in ("any", "all"):
        return list(c["of"])
    if b in ("not", "within", "held_for"):
        return [c["of"]]
    if b == "armed":
        return list(c["arm"]) + list(c["then"])
    return []


def _cond(c: dict, base: str = "1d", depth: int = 0, sell: bool = False) -> dict:
    if depth > MAX_DEPTH:
        raise ValueError(f"logic blocks nest at most {MAX_DEPTH} deep")
    b = c.get("block") if isinstance(c, dict) else None
    if b == "armed":
        if not sell or depth:
            raise ValueError("armed is a sell rule: put it straight in exit_on")
        arm, then = c.get("arm") or [], c.get("then") or []
        if not (isinstance(arm, list) and isinstance(then, list) and 1 <= len(arm) <= 4 and 1 <= len(then) <= 4):
            raise ValueError("armed: 'arm' and 'then' take 1..4 blocks each")
        return {"block": "armed", "arm": [_cond(x, base, depth + 1) for x in arm],
                "then": [_cond(x, base, depth + 1) for x in then]}
    if b in ("not", "within", "held_for"):
        if not isinstance(c.get("of"), dict):
            raise ValueError(f"{b}: 'of' takes one block")
        out = {"block": b, "of": _cond(c["of"], base, depth + 1)}
        if b != "not":
            out["bars"] = _num(c.get("bars", 3), 1, 100, int)
        return out
    if b == "all":
        of = c.get("of") or []
        if not isinstance(of, list) or not 1 <= len(of) <= 6:
            raise ValueError("all: 'of' takes 1..6 blocks")
        return {"block": "all", "of": [_cond(x, base, depth + 1) for x in of]}
    if isinstance(c, dict) and c.get("block") == "compare":
        if c.get("op") not in OPS:
            raise ValueError(f"compare: op must be one of {OPS}")
        right = c.get("right")
        right = _num(right, -1e7, 1e7, float) if isinstance(right, (int, float)) else _ref(right)
        out = {"block": "compare", "left": _ref(c.get("left")), "op": c["op"], "right": right}
        tf = _tf(c, base)
        return {**out, "tf": tf} if tf != base else out
    if isinstance(c, dict) and c.get("block") == "trend":
        if c.get("dir") not in ("rising", "falling"):
            raise ValueError("trend: dir must be rising or falling")
        out = {"block": "trend", "ind": _ref(c.get("ind")), "dir": c["dir"], "bars": _num(c.get("bars", 3), 1, 50, int)}
        if c.get("min_slope"):
            out["min_slope"] = _num(c["min_slope"], 0, 1e6, float)
        tf = _tf(c, base)
        return {**out, "tf": tf} if tf != base else out
    if isinstance(c, dict) and c.get("block") == "any":
        of = c.get("of") or []
        if not isinstance(of, list) or not 1 <= len(of) <= 6:
            raise ValueError("any: 'of' takes 1..6 blocks")
        return {"block": "any", "of": [_cond(x, base, depth + 1) for x in of]}
    if not isinstance(c, dict) or c.get("block") not in BLOCKS:
        raise ValueError(f"unknown block {c.get('block') if isinstance(c, dict) else c!r}")
    _, ps = BLOCKS[c["block"]]
    extra = set(c) - set(ps) - {"block", "tf"}
    if extra:
        raise ValueError(f"{c['block']}: unknown parameter(s) {sorted(extra)}")
    out = {"block": c["block"]}
    for n, (lo, hi, df, typ) in ps.items():
        out[n] = _num(c.get(n, df), lo, hi, typ)
    tf = _tf(c, base)
    return {**out, "tf": tf} if tf != base else out


def cond_tf(c: dict, base: str) -> str:
    """The timeframe a condition votes for (an 'any' block: its members' timeframe when they share one)."""
    if c.get("tf"):
        return c["tf"]
    kids = children(c)
    if kids:
        ts = {cond_tf(x, base) for x in kids}
        if len(ts) == 1:
            return ts.pop()
    return base


def _all_tfs(c: dict, base: str) -> set:
    kids = children(c)
    if kids:
        return {t for x in kids for t in _all_tfs(x, base)}
    return {c.get("tf") or base}


def timeframes(r: dict) -> list:
    """Every timeframe a recipe reads (its trading timeframe first, then coarser), entries and exit signals."""
    base = r.get("tf", "1d")
    ts = {base}
    for c in r["entry"] + r["exit"].get("exit_on", []):
        ts |= _all_tfs(c, base)
    return sorted(ts, key=TFS.index)


def legs(r: dict) -> dict:
    """{timeframe: [entry rules]} coarse first: each timeframe's vote."""
    base = r.get("tf", "1d")
    out = {}
    for c in r["entry"]:
        out.setdefault(cond_tf(c, base), []).append(c)
    return dict(sorted(out.items(), key=lambda kv: -TFS.index(kv[0])))


def validate(r: dict) -> dict:
    """A clean copy of a recipe (numbers clamped to their ranges) or ValueError."""
    if not isinstance(r, dict):
        raise ValueError("a recipe must be an object")
    base = r.get("tf") or "1d"
    if base not in TFS:
        raise ValueError(f"tf must be one of {TFS}")
    entry = r.get("entry") or []
    if not isinstance(entry, list) or not 1 <= len(entry) <= MAX_ENTRY:
        raise ValueError(f"entry needs 1..{MAX_ENTRY} blocks")
    ex = dict(r.get("exit") or {})
    if not isinstance(ex, dict):
        raise ValueError("exit must be an object")
    if "time_stop_days" in ex:                                 # older recipes: days on daily bars
        ex["time_stop_bars"] = ex.pop("time_stop_days")
    extra = set(ex) - set(EXIT) - set(BEHAVIOR) - {"exit_on", "flat_eod", "patience", "protect_uptrend"}
    if extra:
        raise ValueError(f"exit: unknown field(s) {sorted(extra)}")
    exit_ = {n: _num(ex.get(n, df), lo, hi, typ) for n, (lo, hi, df, typ) in EXIT.items()}
    on = ex.get("exit_on") or []
    if not isinstance(on, list) or len(on) > MAX_EXIT_ON:
        raise ValueError(f"exit_on takes at most {MAX_EXIT_ON} blocks")
    exit_["exit_on"] = [_cond(c, base, sell=True) for c in on]
    exit_["flat_eod"] = bool(ex.get("flat_eod")) and base != "1d"
    if ex.get("patience"):
        pin = ex["patience"] if isinstance(ex["patience"], dict) else {}
        exit_["patience"] = {n: _num(pin.get(n, df), lo, hi, typ) for n, (lo, hi, df, typ) in PATIENCE.items()}
    exit_["protect_uptrend"] = bool(ex.get("protect_uptrend"))
    for n, (lo, hi, df, typ) in BEHAVIOR.items():
        if ex.get(n) and _num(ex[n], lo, hi, typ) != df:
            exit_[n] = _num(ex[n], lo, hi, typ)
    if exit_.get("max_layers", 1) == 1:                         # the add rules mean nothing without layers
        exit_.pop("layer_gap_bars", None)
        exit_.pop("add_below_pct", None)
    if not (exit_["stop_pct"] or exit_["atr_stop"] or exit_["target_pct"] or exit_["trail_pct"]
            or exit_["time_stop_bars"] or exit_["exit_on"] or exit_["flat_eod"] or exit_.get("patience")):
        raise ValueError("the recipe needs at least one way out")
    ents, seen = [], set()
    for c in entry:                                             # identical conditions count once
        c = _cond(c, base)
        k = json.dumps(c, sort_keys=True)
        if k not in seen:
            seen.add(k)
            ents.append(c)
    out = {"name": str(r.get("name") or "unnamed")[:60], "idea": str(r.get("idea") or "")[:300],
           "tf": base, "entry": ents, "exit": exit_}
    tfs = sorted({t for c in ents + exit_["exit_on"] for t in _all_tfs(c, base)}, key=TFS.index)
    if len(tfs) > MAX_TFS:                                      # the trading bars alone (price exits) don't count
        raise ValueError(f"a recipe reads at most {MAX_TFS} timeframes (this one reads {', '.join(tfs)})")
    lg = legs(out)
    big = [t for t, cs in lg.items() if len(cs) > MAX_PER_TF]
    if big:
        raise ValueError(f"at most {MAX_PER_TF} entry rules per timeframe ({big[0]} has {len(lg[big[0]])})")
    if r.get("agree") and len(lg) > 1:                          # a vote: N of the timeframes must agree
        a = int(r["agree"])
        if 1 <= a < len(lg):
            out["agree"] = a
    intraday = base != "1d" or any(c.get("tf") not in (None, "1d") for c in ents + exit_["exit_on"])
    if r.get("session") == "24h" and intraday:                  # indicators on around-the-clock bars (bars.py)
        out["session"] = "24h"
    if r.get("hours") == "24h" and base != "1d":               # trades outside regular hours too (gadgets.live)
        out["hours"] = "24h"
    for k, n in (("kind", 20), ("lore", 300), ("title", 60)):
        if r.get(k):
            out[k] = str(r[k])[:n]
    return out


def gid(r: dict) -> str:
    """Stable id from the rules only (same rules = same gadget, whatever the name)."""
    core = json.dumps({"tf": r.get("tf", "1d"), "entry": r["entry"], "exit": r["exit"],
                       **({"session": "24h"} if r.get("session") == "24h" else {}),
                       **({"agree": r["agree"]} if r.get("agree") else {}),
                       **({"hours": "24h"} if r.get("hours") == "24h" else {})}, sort_keys=True)
    return "G-" + hashlib.sha1(core.encode()).hexdigest()[:6]


def _ref_text(r) -> str:
    if not isinstance(r, dict):
        return f"{r:g}"
    ps = {k: v for k, v in r.items() if k not in ("ind", "scale")}
    t = r["ind"] + ("(" + ",".join(f"{v:g}" for v in ps.values()) + ")" if ps else "")
    return (f"{r['scale']:g}×" + t) if r.get("scale") else t


def _cond_text(c: dict) -> str:
    b = c["block"]
    if b == "any":
        return "ANY(" + " | ".join(_cond_text(x) for x in c["of"]) + ")"
    if b == "all":
        return "ALL(" + " & ".join(_cond_text(x) for x in c["of"]) + ")"
    if b == "not":
        return "NOT(" + _cond_text(c["of"]) + ")"
    if b == "within":
        return f"WITHIN {c['bars']} bars(" + _cond_text(c["of"]) + ")"
    if b == "held_for":
        return f"FOR {c['bars']} bars(" + _cond_text(c["of"]) + ")"
    if b == "armed":
        return "ONCE(" + " & ".join(_cond_text(x) for x in c["arm"]) + ") THEN(" + \
            " & ".join(_cond_text(x) for x in c["then"]) + ")"
    tf = f"[{c['tf']}] " if c.get("tf") else ""
    if c["block"] == "compare":
        op = {"crosses_above": "↗", "crosses_below": "↘"}.get(c["op"], c["op"])
        return f"{tf}{_ref_text(c['left'])} {op} {_ref_text(c['right'])}"
    if c["block"] == "trend":
        sl = f" ≥{c['min_slope']:g}/bar" if c.get("min_slope") else ""
        return f"{tf}{_ref_text(c['ind'])} {c['dir']} {c['bars']}{sl}"
    ps = {k: v for k, v in c.items() if k not in ("block", "tf")}
    return tf + c["block"] + ("(" + ", ".join(f"{k}={v:g}" for k, v in ps.items()) + ")" if ps else "")


def describe(r: dict) -> str:
    e = r["exit"]
    outs = [f"{k.replace('_', ' ')} {e[k]:g}" for k in EXIT if e.get(k)]
    outs += ["exit on " + _cond_text(c) for c in e.get("exit_on", [])]
    if e.get("flat_eod"):
        outs.append("flat by the close")
    if e.get("patience"):
        pp = e["patience"]
        outs.append(f"Hunter's Patience trail (after {pp['act_atr']:g}xATR gain; k {pp['k_strong']:g}/{pp['k_up']:g}/"
                    f"{pp['k_weak']:g}/{pp['k_down']:g} by trend)")
    if e.get("protect_uptrend"):
        outs.append("no time stop in an uptrend")
    if e.get("min_hold_bars"):
        outs.append(f"sell rules wait {e['min_hold_bars']} bars")
    if e.get("cooldown_bars"):
        outs.append(f"no new buy for {e['cooldown_bars']} bars after a sell")
    if e.get("max_layers", 1) > 1:
        outs.append(f"scale in up to {e['max_layers']} buys on fresh signals"
                    + (f" {e['layer_gap_bars']}+ bars apart" if e.get("layer_gap_bars") else "")
                    + (f" each {e['add_below_pct']:g}%+ under the last" if e.get("add_below_pct") else ""))
    sess = (" · 24h indicators" if r.get("session") == "24h" else "") + \
        (" · trades outside regular hours" if r.get("hours") == "24h" else "")
    return f"[{r.get('tf', '1d')}{sess}] IN: " + entry_text(r) + " | OUT: " + ", ".join(outs)


def agree_words(r: dict) -> str:
    n = len(legs(r))
    if n < 2:
        return ""
    a = r.get("agree") or n
    return f"all {n} timeframes agree" if a >= n else f"any {a} of {n} timeframes agree"


def entry_text(r: dict) -> str:
    lg = legs(r)
    if len(lg) < 2:
        return " & ".join(_cond_text(c) for c in r["entry"])
    return " + ".join("{" + " & ".join(_cond_text(c) for c in cs) + "}" for cs in lg.values()) + f" ({agree_words(r)})"



# ---------------- evaluation on bars ----------------

def _epoch(d: str, tf: str) -> float:
    """Bar END time (epoch seconds). Daily bars end at the day's 21:00Z (after any US close)."""
    if len(d) <= 10:
        return datetime.fromisoformat(d + "T21:00:00+00:00").timestamp()
    return datetime.fromisoformat(d.replace("Z", "+00:00")).timestamp() + TF_MIN[tf] * 60


_ET = ZoneInfo("America/New_York")


def phase_of(when) -> str:
    """Robinhood's trading session at a moment (a datetime or an ISO time, UTC if no zone): regular 9:30-16:00
    Mon-Fri; extended 7:00-9:30 and 16:00-20:00 Mon-Fri; overnight 20:00-4:00 from Sunday night to Friday morning
    (the 24 Hour Market); otherwise closed. The same clock as rh_individual.broker.phase()."""
    if isinstance(when, str):
        when = datetime.fromisoformat(when.replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    t = when.astimezone(_ET)
    hm, wd = (t.hour, t.minute), t.weekday()
    if wd < 5 and (9, 30) <= hm < (16, 0):
        return "regular"
    if wd < 5 and ((7, 0) <= hm < (9, 30) or (16, 0) <= hm < (20, 0)):
        return "extended"
    if (hm >= (20, 0) and wd in (6, 0, 1, 2, 3)) or (hm < (4, 0) and wd in (0, 1, 2, 3, 4)):
        return "overnight"
    return "closed"


class Series:
    """Indicator series over one ticker's bars (any timeframe), computed once per parameter set."""

    def __init__(self, bars: list, tf: str = "1d"):
        self.bars, self.tf = bars, tf
        self.d = [b["date"] for b in bars]
        self.o = [float(b["open"]) for b in bars]
        self.h = [float(b["high"]) for b in bars]
        self.l = [float(b["low"]) for b in bars]
        self.c = [float(b["close"]) for b in bars]
        self.v = [float(b.get("volume") or 0) for b in bars]
        self.rth = [b.get("rth", True) for b in bars]        # overlaps the regular session (orders can fill)
        self.judge = [b.get("judge", True) for b in bars]    # ends during regular hours (a decision can be acted on)
        self._m = {}

    def _memo(self, key, fn):
        if key not in self._m:
            self._m[key] = fn()
        return self._m[key]

    def phases(self) -> list:
        """The trading session each bar starts in (phase_of); daily bars are 'regular'."""
        if self.tf == "1d":
            return ["regular"] * len(self.d)
        return self._memo(("phases",), lambda: [phase_of(d) for d in self.d])

    def ind(self, r: dict) -> list:
        """The series for an indicator reference {"ind": name, params..., "scale"?}."""
        key = json.dumps(r, sort_keys=True)
        if key not in self._m:
            ps, _, fn = ta.IND[r["ind"]]
            v = fn(self, **{k: r[k] for k in ps})
            sc = r.get("scale")
            self._m[key] = [None if x is None else x * sc for x in v] if sc else v
        return self._m[key]

    def ends(self) -> list:
        return self._memo(("ends",), lambda: [_epoch(d, self.tf) for d in self.d])

    def ema(self, n):
        return self._memo(("ema", n), lambda: ind.ema(self.c, n))

    def atr(self, n=14):
        return self._memo(("atr", n), lambda: ind.atr(self.bars, n))

    def rsi(self, n):
        def f():
            g = [0.0] + [max(0.0, b - a) for a, b in zip(self.c, self.c[1:])]
            lo = [0.0] + [max(0.0, a - b) for a, b in zip(self.c, self.c[1:])]
            ag, al = ind._wilder(g, n), ind._wilder(lo, n)
            return [None if a is None or i < n else (100.0 if b == 0 else 100 - 100 / (1 + a / b))
                    for i, (a, b) in enumerate(zip(ag, al))]
        return self._memo(("rsi", n), f)

    def macd_hist(self):
        def f():
            line = [a - b for a, b in zip(ind.ema(self.c, 12), ind.ema(self.c, 26))]
            sig = ind.ema(line, 9)
            return [None if i < 34 else x - s for i, (x, s) in enumerate(zip(line, sig))]
        return self._memo(("macd",), f)

    def adx(self, n):
        def f():
            pdm, ndm = [0.0], [0.0]
            for i in range(1, len(self.c)):
                up, dn = self.h[i] - self.h[i - 1], self.l[i - 1] - self.l[i]
                pdm.append(up if up > dn and up > 0 else 0.0)
                ndm.append(dn if dn > up and dn > 0 else 0.0)
            tr = ind._wilder(ind.true_ranges(self.bars), n)
            sp, sn = ind._wilder(pdm, n), ind._wilder(ndm, n)
            dx = []
            for t, a, b in zip(tr, sp, sn):
                if t is None or a is None or b is None or t == 0:
                    dx.append(None)
                    continue
                pdi, ndi = 100 * a / t, 100 * b / t
                dx.append(100 * abs(pdi - ndi) / (pdi + ndi) if pdi + ndi else 0.0)
            out, s, seen = [], None, []
            for d in dx:
                if d is None:
                    out.append(None)
                    continue
                seen.append(d)
                if len(seen) < n:
                    out.append(None)
                    continue
                s = sum(seen[:n]) / n if s is None else (s * (n - 1) + d) / n
                out.append(s)
            return out
        return self._memo(("adx", n), f)

    def supertrend(self, n, mult):
        def f():
            a = self.atr(n)
            fu = fl = None
            direction, started, out = 1, False, []
            for i in range(len(self.c)):
                if a[i] is None:
                    out.append(None)
                    continue
                mid = (self.h[i] + self.l[i]) / 2
                bu, bl = mid + mult * a[i], mid - mult * a[i]
                pc = self.c[i - 1] if i else self.c[i]
                fu = bu if fu is None or bu < fu or pc > fu else fu
                fl = bl if fl is None or bl > fl or pc < fl else fl
                if not started:
                    direction, started = (1 if self.c[i] >= fl else -1), True
                elif direction == 1 and self.c[i] < fl:
                    direction = -1
                elif direction == -1 and self.c[i] > fu:
                    direction = 1
                out.append(direction)
            return out
        return self._memo(("st", n, mult), f)

    def avg_vol(self, n):
        def f():
            out, s = [], 0.0
            for i, x in enumerate(self.v):
                s += x
                if i >= n:
                    s -= self.v[i - n]
                out.append(s / n if i >= n - 1 else None)
            return out
        return self._memo(("vol", n), f)

    def trend(self, i: int):
        """The Fox's trend label at bar i (as indicators.trend_health): strong_up / up / weakening / down."""
        def f():
            st = ta.i_supertrend(self, 10, 3.0)
            e20, e50 = ta.ema(self.c, 20), ta.ema(self.c, 50)
            adx = ta.i_adx(self, 14)
            mh = ta.i_macd_hist(self, 12, 26, 9)
            out = []
            for k in range(len(self.c)):
                if k < 54 or st[k] is None:
                    out.append(None)
                elif st[k] == 1:
                    c = self.c[k]
                    if c > e20[k] > e50[k] and (adx[k] or 0) >= 25 and (mh[k] or 0) > 0:
                        out.append("strong_up")
                    elif c > e50[k] and e20[k] > e50[k]:
                        out.append("up")
                    else:
                        out.append("weakening")
                else:
                    out.append("down")
            return out
        return self._memo(("trend",), f)[i]

    # ---- one condition at day i (only data up to and including day i) ----
    def check(self, c: dict, i: int) -> bool:
        b, h, l, cl, o = c["block"], self.h, self.l, self.c, self.o
        if i < 1:
            return False
        if b == "any":
            return any(self.check(x, i) for x in c["of"])
        if b == "fox_dip":
            if i < 20:
                return False
            hi = max(h[i - 20:i])
            return (hi - cl[i]) / hi * 100 >= c["dip_pct"] and cl[i] > h[i - 1]
        if b == "fox_breakout":
            lb = c["lookback"]
            if i < max(lb, 21):
                return False
            st = self.ind({"ind": "supertrend", "period": 10, "mult": 3.0})[i]
            avg = sum(self.v[i - 20:i]) / 20
            return cl[i] > max(h[i - lb:i]) and st == 1 and bool(avg) and self.v[i] / avg >= c["volume_mult"]
        if b == "fox_pullback":
            tr = self.trend(i)
            e20 = self.ema(20)[i]
            return tr in ("up", "strong_up") and l[i] <= e20 * (1 + c["touch_pct"] / 100) and cl[i] > e20 \
                and cl[i] > cl[i - 1]
        if b == "fox_reversal":
            look = c["look"]
            if i < max(61, look + 10):
                return False
            r60 = (cl[i] / cl[i - 60] - 1) * 100
            r20 = (cl[i] / cl[i - 20] - 1) * 100
            e50, a14 = self.ema(50)[i], self.atr(14)[i] or 0
            sold = r60 <= c["selloff60"] or (r20 <= c["selloff20"] and cl[i] < e50 - 2 * a14)
            rs = [x for x in self.rsi(14)[i - look:i + 1] if x is not None]
            return bool(sold and rs and min(rs) < c["oversold"] and rs[-1] >= min(rs) + c["turn"]
                        and min(l[i - 4:i + 1]) > min(l[i - 9:i - 4]) and cl[i] > self.ema(10)[i])
        if b == "dip_from_high":
            lb = c["lookback"]
            if i < lb:
                return False
            hi = max(h[i - lb + 1:i + 1])
            d = (hi - cl[i]) / hi * 100
            return c["min_pct"] <= d <= c["max_pct"]
        if b == "close_above_prior_high":
            return cl[i] > h[i - 1]
        if b in ("breakout_high", "breakdown_low"):
            lb = c["lookback"]
            if i < lb:
                return False
            return cl[i] > max(h[i - lb:i]) if b == "breakout_high" else cl[i] < min(l[i - lb:i])
        if b in ("rsi_below", "rsi_above"):
            r = self.rsi(c["period"])[i]
            return r is not None and (r < c["level"] if b == "rsi_below" else r > c["level"])
        if b in ("ema_cross_up", "ema_cross_down"):
            f, s = self.ema(c["fast"]), self.ema(c["slow"])
            if i < c["slow"]:
                return False
            return (f[i] > s[i] and f[i - 1] <= s[i - 1]) if b == "ema_cross_up" else (f[i] < s[i] and f[i - 1] >= s[i - 1])
        if b in ("price_above_ema", "price_below_ema"):
            if i < c["period"]:
                return False
            e = self.ema(c["period"])[i]
            return cl[i] > e if b == "price_above_ema" else cl[i] < e
        if b == "ema_rising":
            if i < c["period"] + c["days"]:
                return False
            e = self.ema(c["period"])
            return e[i] > e[i - c["days"]]
        if b == "pullback_to_ema":
            if i < c["period"]:
                return False
            e = self.ema(c["period"])[i]
            return l[i] <= e * (1 + c["within_pct"] / 100) and cl[i] > e
        if b in ("macd_cross_up", "macd_cross_down"):
            m = self.macd_hist()
            if m[i] is None or m[i - 1] is None:
                return False
            return (m[i] > 0 >= m[i - 1]) if b == "macd_cross_up" else (m[i] < 0 <= m[i - 1])
        if b in ("adx_above", "adx_below"):
            a = self.adx(c["period"])[i]
            return a is not None and (a > c["level"] if b == "adx_above" else a < c["level"])
        if b in ("supertrend_up", "supertrend_down"):
            d = self.supertrend(c["period"], c["mult"])[i]
            return d is not None and d == (1 if b == "supertrend_up" else -1)
        if b == "volume_surge":
            a = self.avg_vol(c["lookback"])[i - 1]
            return bool(a) and self.v[i] > c["mult"] * a
        if b == "gap_down":
            return o[i] <= cl[i - 1] * (1 - c["min_pct"] / 100)
        if b == "gap_up":
            return o[i] >= cl[i - 1] * (1 + c["min_pct"] / 100)
        if b in ("down_days", "up_days"):
            n = c["days"]
            if i < n:
                return False
            pairs = [(cl[k - 1], cl[k]) for k in range(i - n + 1, i + 1)]
            return all(b_ < a_ for a_, b_ in pairs) if b == "down_days" else all(b_ > a_ for a_, b_ in pairs)
        if b == "atr_pct_between":
            a = self.atr(14)[i]
            return a is not None and c["min"] <= a / cl[i] * 100 <= c["max"]
        if b in ("return_over", "return_under"):
            n = c["days"]
            if i < n:
                return False
            r = (cl[i] / cl[i - n] - 1) * 100
            return r >= c["min_pct"] if b == "return_over" else r <= c["max_pct"]
        if b == "inside_day":
            return h[i] <= h[i - 1] and l[i] >= l[i - 1]
        raise ValueError(f"unknown block {b}")

    def all(self, conds: list, i: int) -> bool:
        return all(self.check(c, i) for c in conds)


def _cmp(a, op, b, a0, b0) -> bool:
    if a is None or b is None:
        return False
    if op == "<":
        return a < b
    if op == ">":
        return a > b
    if a0 is None or b0 is None:
        return False
    return (a > b and a0 <= b0) if op == "crosses_above" else (a < b and a0 >= b0)


class Multi:
    """A recipe's view of one ticker: its base timeframe plus any coarser timeframes it reads.
    Coarser bars are aligned so that base bar i only sees coarser bars that had CLOSED by bar i's end."""

    def __init__(self, data: dict, base: str, fill: list | None = None):
        """data: {tf: bars} the indicators read; base: the recipe's timeframe. fill: other bars of the base timeframe
        that trades happen on (around-the-clock bars for a strategy whose indicators read regular hours, when items
        trade outside them): the indicators then see only regular bars that have closed."""
        self.base = base
        self.S = {tf: Series(b, tf) for tf, b in data.items() if isinstance(b, list) and b}
        self.split = bool(fill)
        self.b = Series(fill, base) if fill else (self.S.get(base) or Series([], base))
        self.hours = None                                   # the sessions trades may fill in (None: regular hours)
        self._map = {}

    def idx(self, tf: str, i: int):
        """Index of the last bar of `tf` that has closed by the end of base bar i (None if none)."""
        if tf == self.base and not self.split:
            return i
        if tf not in self._map:
            S = self.S.get(tf)
            if S is None:
                self._map[tf] = None
            else:
                ends, bends = S.ends(), self.b.ends()
                self._map[tf] = [bisect.bisect_right(ends, e) - 1 for e in bends]
        m = self._map[tf]
        if m is None:
            return None
        j = m[i]
        return j if j >= 0 else None

    def check(self, c: dict, i: int) -> bool:
        blk = c["block"]
        if blk == "any":
            return any(self.check(x, i) for x in c["of"])
        if blk == "all":
            return all(self.check(x, i) for x in c["of"])
        if blk == "not":
            return i >= 1 and not self.check(c["of"], i)
        if blk == "within":
            return any(self.check(c["of"], i - k) for k in range(c["bars"]) if i - k >= 1)
        if blk == "held_for":
            return i - c["bars"] + 1 >= 1 and all(self.check(c["of"], i - k) for k in range(c["bars"]))
        if blk == "armed":
            raise ValueError("armed is a sell rule: use exit_hit")
        tf = c.get("tf") or self.base
        if blk not in ("compare", "trend") and tf == self.base and not self.split:
            return self.b.check(c, i)
        j = self.idx(tf, i)
        if j is None or j < 1:
            return False
        S = self.S[tf]
        if blk not in ("compare", "trend"):
            return S.check(c, j)
        if blk == "trend":
            v = S.ind(c["ind"])
            n = c["bars"]
            if j < n or v[j] is None or v[j - n] is None:
                return False
            m = c.get("min_slope", 0) * n
            return v[j] - v[j - n] > m if c["dir"] == "rising" else v[j] - v[j - n] < -m
        a = S.ind(c["left"])
        if isinstance(c["right"], dict):
            b = S.ind(c["right"])
            return _cmp(a[j], c["op"], b[j], a[j - 1], b[j - 1])
        return _cmp(a[j], c["op"], c["right"], a[j - 1], c["right"])

    def all(self, conds: list, i: int) -> bool:
        return all(self.check(c, i) for c in conds)

    def exit_hit(self, rules: list, i: int, mem: dict) -> bool:
        """The sell rules at bar i of an open trade. mem (kept with the trade) remembers which armed rules have
        armed since the buy; call it at every decision bar of the trade so arming is never missed."""
        hit = False
        for k, c in enumerate(rules):
            if c["block"] == "armed":
                key = str(k)
                if not mem.get(key) and self.all(c["arm"], i):
                    mem[key] = True
                if mem.get(key) and self.all(c["then"], i):
                    hit = True
            elif not hit and self.check(c, i):
                hit = True
        return hit

    def entry(self, r: dict, i: int) -> bool:
        """The recipe's entry at bar i: every rule (default), or with "agree": N, at least N timeframes whose rules
        all hold (each timeframe votes with all of its own rules)."""
        a = r.get("agree")
        if not a:
            return self.all(r["entry"], i)
        yes = 0
        lg = legs(r)
        for k, cs in enumerate(lg.values()):
            if self.all(cs, i):
                yes += 1
            if yes >= a:
                return True
            if yes + len(lg) - k - 1 < a:
                return False
        return False


# ---------------- a recipe, rule by rule, in plain words (for the app) ----------------

IND_NAMES = {
    "close": "price", "open": "the open", "high": "the high", "low": "the low", "volume": "volume",
    "volume_sma": "average volume", "sma": "simple moving average", "ema": "exponential moving average",
    "wma": "weighted moving average", "vwap": "VWAP", "bb_upper": "upper Bollinger band",
    "bb_middle": "middle Bollinger band", "bb_lower": "lower Bollinger band", "bb_pctb": "Bollinger %B",
    "bb_width": "Bollinger band width", "kc_upper": "upper Keltner channel", "kc_lower": "lower Keltner channel",
    "donchian_high": "Donchian high (prior bars)", "donchian_low": "Donchian low (prior bars)", "psar": "Parabolic SAR",
    "ichimoku_tenkan": "Ichimoku tenkan", "ichimoku_kijun": "Ichimoku kijun", "ichimoku_span_a": "Ichimoku cloud span A",
    "ichimoku_span_b": "Ichimoku cloud span B", "rsi": "RSI", "stoch_k": "Stochastic %K", "stoch_d": "Stochastic %D",
    "stochrsi": "Stochastic RSI", "williams_r": "Williams %R", "cci": "CCI", "mfi": "Money Flow Index",
    "roc": "rate of change", "adx": "ADX (trend strength)", "plus_di": "+DI (buying pressure)",
    "minus_di": "-DI (selling pressure)", "aroon_up": "Aroon up", "aroon_down": "Aroon down", "aroon_osc": "Aroon oscillator",
    "cmf": "Chaikin Money Flow", "atr": "ATR", "atr_pct": "ATR % of price", "obv": "on-balance volume",
    "obv_ema": "average on-balance volume", "macd": "MACD line", "macd_signal": "MACD signal line",
    "macd_hist": "MACD histogram", "supertrend": "Supertrend direction (+1 up / -1 down)",
}
OP_WORDS = {"<": "is below", ">": "is above", "crosses_above": "crosses above", "crosses_below": "crosses below"}


def _ref_words(r) -> str:
    if not isinstance(r, dict):
        return f"{r:g}"
    ps = {k: v for k, v in r.items() if k not in ("ind", "scale")}
    w = IND_NAMES.get(r["ind"], r["ind"]) + (" (" + ", ".join(f"{k} {v:g}" for k, v in ps.items()) + ")" if ps else "")
    return (f"{r['scale']:g} × " + w) if r.get("scale") else w


def cond_words(c: dict) -> str:
    """One condition in plain words."""
    b = c["block"]
    if b == "any":
        return "any one of: " + "; ".join(cond_words(x) for x in c["of"])
    if b == "all":
        return "all of: " + "; ".join(cond_words(x) for x in c["of"])
    if b == "not":
        return "NOT (" + cond_words(c["of"]) + ")"
    if b == "within":
        return f"at least once in the last {c['bars']} bars: " + cond_words(c["of"])
    if b == "held_for":
        return f"on each of the last {c['bars']} bars: " + cond_words(c["of"])
    if b == "armed":
        return (" and ".join(cond_words(x) for x in c["then"]) + ", but only after this has held at a bar's close "
                "since the buy (it then stays armed): " + " and ".join(cond_words(x) for x in c["arm"]))
    if b == "compare":
        return f"{_ref_words(c['left'])} {OP_WORDS.get(c['op'], c['op'])} {_ref_words(c['right'])}"
    if b == "trend":
        sl = f" by at least {c['min_slope']:g} a bar on average" if c.get("min_slope") else ""
        return f"{_ref_words(c['ind'])} is {c['dir']} over {c['bars']} bars{sl}"
    return BLOCKS.get(b, (b,))[0] + " (" + ", ".join(f"{k} {v:g}" for k, v in c.items() if k != "block") + ")" \
        if len(c) > 1 else BLOCKS.get(b, (b,))[0]


def _inds(c: dict) -> list:
    if children(c):
        return [i for x in children(c) for i in _inds(x)]
    if c["block"] == "compare":
        return [c["left"]["ind"]] + ([c["right"]["ind"]] if isinstance(c["right"], dict) else [])
    if c["block"] == "trend":
        return [c["ind"]["ind"]]
    return [c["block"]]


def parts(r: dict) -> list:
    """[(role, timeframe, exact rule, plain words)] for every rule of a recipe, entries first then exits."""
    base = r.get("tf", "1d")
    out = []
    lg = legs(r)
    if len(lg) > 1:                                             # one vote per timeframe
        n = 0
        for tf, cs in lg.items():
            for k, c in enumerate(cs, 1):
                n += 1
                head = (f"buy when {agree_words(r)} (a timeframe agrees when all its rules hold); " if n == 1 else "")
                out.append((f"{tf} vote, rule {k}", tf, _cond_text(c), head + cond_words(c)))
    else:
        k = 0
        for n, c in enumerate(r["entry"], 1):
            tf = c.get("tf") or base
            if tf != base:
                role = "Trend filter"
            else:
                k += 1
                role = f"Entry {k}"
            out.append((role, tf, _cond_text(c), ("all entry rules must hold at a bar's close; " if n == 1 else "") + cond_words(c)))
    e = r["exit"]
    lvl = {"target_pct": ("Exit: target", "sell when up {v:g}%"), "stop_pct": ("Exit: stop", "sell when down {v:g}% (not under the Oath)"),
           "atr_stop": ("Exit: ATR stop", "sell {v:g} × ATR below the buy (not under the Oath)"),
           "trail_pct": ("Exit: trailing stop", "trail {v:g}% below the best price"),
           "trail_after_pct": ("Exit: trail starts", "the trailing stop starts once up {v:g}%"),
           "time_stop_bars": ("Exit: time stop", "sell after {v:g} bars if allowed"),
           "min_hold_bars": ("Exit: minimum hold", "sell rules and the time stop wait {v:g} bars after the buy"),
           "cooldown_bars": ("Cooldown", "no new buy for {v:g} bars after a sell"),
           "max_layers": ("Scale in", "buy again on each new buy signal while holding, up to {v:g} buys, each "
                                      "1/{v:g} of the full size; any sell sells them all"),
           "layer_gap_bars": ("Scale in: spacing", "at least {v:g} bars between buys"),
           "add_below_pct": ("Scale in: only lower", "add only {v:g}% or more under the last buy")}
    for k, (role, words) in lvl.items():
        if e.get(k):
            out.append((role, base, f"{k.replace('_', ' ')} {e[k]:g}", words.format(v=e[k])))
    for c in e.get("exit_on", []):
        out.append(("Exit signal", c.get("tf") or base, _cond_text(c), "sell at the next open when " + cond_words(c)))
    if r.get("hours") == "24h":
        out.append(("Trading hours", base, "regular + extended (+ overnight)",
                    "trades in pre-market and after-hours too, and in the overnight market where the ticker has it "
                    "(limit orders; as far as the enchanted-item trading-hours setting allows)"))
    if e.get("flat_eod"):
        out.append(("Exit: flat by the close", base, "flat by the close", "sell at the session's last close (if allowed)"))
    if e.get("patience"):
        p = e["patience"]
        out.append(("Exit: Hunter's Patience", "1d", f"ATR trail k {p['k_strong']:g}/{p['k_up']:g}/{p['k_weak']:g}/{p['k_down']:g}",
                    f"after a {p['act_atr']:g}×ATR gain, trail k×ATR below the peak, k by trend strength"))
    return out


def indicator_summary(r: dict) -> str:
    seen = []
    for c in r["entry"] + r["exit"].get("exit_on", []):
        for i in _inds(c):
            if i not in seen and i != "close":
                seen.append(i)
    n = len(parts(r))
    return (", ".join(seen) or "price only") + f"  ({n} rules)"
