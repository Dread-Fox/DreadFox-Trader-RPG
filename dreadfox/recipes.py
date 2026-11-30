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
from datetime import datetime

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
MAX_ENTRY, MAX_EXIT_ON = 6, 3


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


def _cond(c: dict, base: str = "1d") -> dict:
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
        tf = _tf(c, base)
        return {**out, "tf": tf} if tf != base else out
    if isinstance(c, dict) and c.get("block") == "any":
        of = c.get("of") or []
        if not isinstance(of, list) or not 1 <= len(of) <= 6 or any(isinstance(x, dict) and x.get("block") == "any"
                                                                      for x in of):
            raise ValueError("any: 'of' takes 1..6 conditions (no nested any)")
        return {"block": "any", "of": [_cond(x, base) for x in of]}
    if not isinstance(c, dict) or c.get("block") not in BLOCKS:
        raise ValueError(f"unknown block {c.get('block') if isinstance(c, dict) else c!r}")
    _, ps = BLOCKS[c["block"]]
    extra = set(c) - set(ps) - {"block"}
    if extra:
        raise ValueError(f"{c['block']}: unknown parameter(s) {sorted(extra)}")
    out = {"block": c["block"]}
    for n, (lo, hi, df, typ) in ps.items():
        out[n] = _num(c.get(n, df), lo, hi, typ)
    return out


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
    extra = set(ex) - set(EXIT) - {"exit_on", "flat_eod", "patience", "protect_uptrend"}
    if extra:
        raise ValueError(f"exit: unknown field(s) {sorted(extra)}")
    exit_ = {n: _num(ex.get(n, df), lo, hi, typ) for n, (lo, hi, df, typ) in EXIT.items()}
    on = ex.get("exit_on") or []
    if not isinstance(on, list) or len(on) > MAX_EXIT_ON:
        raise ValueError(f"exit_on takes at most {MAX_EXIT_ON} blocks")
    exit_["exit_on"] = [_cond(c, base) for c in on]
    exit_["flat_eod"] = bool(ex.get("flat_eod")) and base != "1d"
    if ex.get("patience"):
        pin = ex["patience"] if isinstance(ex["patience"], dict) else {}
        exit_["patience"] = {n: _num(pin.get(n, df), lo, hi, typ) for n, (lo, hi, df, typ) in PATIENCE.items()}
    exit_["protect_uptrend"] = bool(ex.get("protect_uptrend"))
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
    for k, n in (("kind", 20), ("lore", 300), ("title", 60)):
        if r.get(k):
            out[k] = str(r[k])[:n]
    return out


def gid(r: dict) -> str:
    """Stable id from the rules only (same rules = same gadget, whatever the name)."""
    core = json.dumps({"tf": r.get("tf", "1d"), "entry": r["entry"], "exit": r["exit"]}, sort_keys=True)
    return "G-" + hashlib.sha1(core.encode()).hexdigest()[:6]


def _ref_text(r) -> str:
    if not isinstance(r, dict):
        return f"{r:g}"
    ps = {k: v for k, v in r.items() if k not in ("ind", "scale")}
    t = r["ind"] + ("(" + ",".join(f"{v:g}" for v in ps.values()) + ")" if ps else "")
    return (f"{r['scale']:g}×" + t) if r.get("scale") else t


def _cond_text(c: dict) -> str:
    if c["block"] == "any":
        return "ANY(" + " | ".join(_cond_text(x) for x in c["of"]) + ")"
    tf = f"[{c['tf']}] " if c.get("tf") else ""
    if c["block"] == "compare":
        op = {"crosses_above": "↗", "crosses_below": "↘"}.get(c["op"], c["op"])
        return f"{tf}{_ref_text(c['left'])} {op} {_ref_text(c['right'])}"
    if c["block"] == "trend":
        return f"{tf}{_ref_text(c['ind'])} {c['dir']} {c['bars']}"
    ps = {k: v for k, v in c.items() if k != "block"}
    return c["block"] + ("(" + ", ".join(f"{k}={v:g}" for k, v in ps.items()) + ")" if ps else "")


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
    return f"[{r.get('tf', '1d')}] IN: " + " & ".join(_cond_text(c) for c in r["entry"]) + " | OUT: " + ", ".join(outs)


# ---------------- evaluation on bars ----------------

def _epoch(d: str, tf: str) -> float:
    """Bar END time (epoch seconds). Daily bars end at the day's 21:00Z (after any US close)."""
    if len(d) <= 10:
        return datetime.fromisoformat(d + "T21:00:00+00:00").timestamp()
    return datetime.fromisoformat(d.replace("Z", "+00:00")).timestamp() + TF_MIN[tf] * 60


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
        self._m = {}

    def _memo(self, key, fn):
        if key not in self._m:
            self._m[key] = fn()
        return self._m[key]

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

    def __init__(self, data: dict, base: str):
        """data: {tf: bars}; base: the recipe's timeframe."""
        self.base = base
        self.S = {tf: Series(b, tf) for tf, b in data.items() if b}
        self.b = self.S.get(base) or Series([], base)
        self._map = {}

    def idx(self, tf: str, i: int):
        """Index of the last bar of `tf` that has closed by the end of base bar i (None if none)."""
        if tf == self.base:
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
        if blk not in ("compare", "trend"):
            return self.b.check(c, i)
        tf = c.get("tf") or self.base
        j = self.idx(tf, i)
        if j is None or j < 1:
            return False
        S = self.S[tf]
        if blk == "trend":
            v = S.ind(c["ind"])
            n = c["bars"]
            if j < n or v[j] is None or v[j - n] is None:
                return False
            return v[j] > v[j - n] if c["dir"] == "rising" else v[j] < v[j - n]
        a = S.ind(c["left"])
        if isinstance(c["right"], dict):
            b = S.ind(c["right"])
            return _cmp(a[j], c["op"], b[j], a[j - 1], b[j - 1])
        return _cmp(a[j], c["op"], c["right"], a[j - 1], c["right"])

    def all(self, conds: list, i: int) -> bool:
        return all(self.check(c, i) for c in conds)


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
    if b == "compare":
        return f"{_ref_words(c['left'])} {OP_WORDS.get(c['op'], c['op'])} {_ref_words(c['right'])}"
    if b == "trend":
        return f"{_ref_words(c['ind'])} is {c['dir']} over {c['bars']} bars"
    return BLOCKS.get(b, (b,))[0] + " (" + ", ".join(f"{k} {v:g}" for k, v in c.items() if k != "block") + ")" \
        if len(c) > 1 else BLOCKS.get(b, (b,))[0]


def _inds(c: dict) -> list:
    if c["block"] == "any":
        return [i for x in c["of"] for i in _inds(x)]
    if c["block"] == "compare":
        return [c["left"]["ind"]] + ([c["right"]["ind"]] if isinstance(c["right"], dict) else [])
    if c["block"] == "trend":
        return [c["ind"]["ind"]]
    return [c["block"]]


def parts(r: dict) -> list:
    """[(role, timeframe, exact rule, plain words)] for every rule of a recipe, entries first then exits."""
    base = r.get("tf", "1d")
    out = []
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
           "time_stop_bars": ("Exit: time stop", "sell after {v:g} bars if allowed")}
    for k, (role, words) in lvl.items():
        if e.get(k):
            out.append((role, base, f"{k.replace('_', ' ')} {e[k]:g}", words.format(v=e[k])))
    for c in e.get("exit_on", []):
        out.append(("Exit signal", c.get("tf") or base, _cond_text(c), "sell at the next open when " + cond_words(c)))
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
