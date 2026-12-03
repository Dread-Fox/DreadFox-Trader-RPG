"""🗺 The Treasure Map: work backwards from the treasure.

You mark on a ticker's chart where you would have bought (▲) and sold (▼). The search then tries a very large
number of indicator conditions and their combinations, brute force like a hash cracker, and lists the ones whose
signals land closest to your arrows. The best are rebuilt as real strategies (recipes), replayed by the backtester,
and can be saved as lab runs (then handed in like any other).

How a fit is scored
- A condition (or an AND of up to 4) fires a buy at a bar's close; the order fills at the next bar's open. A fill
  within `tol` bars of an arrow hits that arrow.
- recall = the share of your arrows it hit; precision = the share of its signals that hit an arrow.
  match = F1 of the two (both must be high). Ties go to fewer conditions, then to signals closer to the arrows.
- Only the stretch you marked is judged (first arrow to last, plus a margin): signals elsewhere neither help nor hurt.
- Position-aware: while you are holding (from a ▲ to the next ▼) a buy signal is no miss (you could not buy
  again), and while you are out a sell signal is no miss.
- Held-out check: with 6+ arrows, the latest quarter of your arrows is kept out of the search and only used to
  test the finalists (does the pattern also find the arrows it never saw?).
- Finalists: the best buy rules x the best sell rules are replayed as whole strategies by the backtester (with the
  Oath), and ranked by how well their ACTUAL trades match your arrows; their profit is shown beside it.

Around the clock: an intraday timeframe also comes as "24h:TF" (e.g. 24h:5m), the archive's bars with pre-market,
after-hours and overnight candles. Its fits are 24h strategies (indicators on those bars, "session": "24h") that may
also trade outside regular hours ("hours": "24h"), as far as Control allows (gadgets.live.trade_hours); the replay
uses that setting.

  .venv/bin/python -m dreadfox.treasure search SYM [TF] [--budget S] [--tol N]      (TF e.g. 5m or 24h:5m)
  .venv/bin/python -m dreadfox.treasure show SYM [TF]
"""
import json
import os
import sys
import time

import numpy as np

from dreadfox import backtest, game, recipes, ta

DIR = game.STATE / "treasure"
MAX_DEPTH = 4                       # conditions ANDed together at most
TOP_KEEP = 2000                     # best combinations kept per side (also the pool the next depth grows from)
FINAL_BUYS, FINAL_SELLS = 12, 12    # buy rules x sell rules replayed as whole strategies
SPEC = {"budget_s": 60, "tol": 2}
SIMPLER = 0.01                      # each extra condition must add this much match to rank higher (Occam)
# the tunes of each compound setup (recipes.COMPOUND) the search tries; the breeder tunes them further
COMPOUND_TUNES = {
    **{b: [{}, dict(tenkan=7, kijun=22, senkou=44)] for b in (
        "ichimoku_above_cloud", "ichimoku_below_cloud", "ichimoku_in_cloud", "ichimoku_kumo_breakout",
        "ichimoku_kumo_breakdown", "ichimoku_kumo_twist_up", "ichimoku_kumo_twist_down", "ichimoku_chikou_up",
        "ichimoku_chikou_down", "ichimoku_kijun_bounce")},
    "ichimoku_tk_cross_up": [{}, dict(strength=2), dict(strength=3), dict(strength=3, tenkan=7, kijun=22, senkou=44)],
    "ichimoku_tk_cross_down": [{}, dict(strength=2), dict(strength=3)],
    "ichimoku_strong_bull": [{}, dict(need=3), dict(need=3, tenkan=7, kijun=22, senkou=44)],
    "ichimoku_strong_bear": [{}, dict(need=3)],
    # the old Indicator Forge's conditions (recipes.FORGE): their defaults, and a second tune where one reads well
    **{b: [{}] for b in __import__("dreadfox.recipes", fromlist=["FORGE"]).FORGE},
    "ttm_fired_long": [{}, dict(within=3)], "ttm_fired_short": [{}, dict(within=3)],
    "ha_bull_run": [{}, dict(bars=3)], "ha_bear_run": [{}, dict(bars=3)], "ha_flip_bull": [{}, dict(bars=3)],
    "ha_flip_bear": [{}, dict(bars=3)],
    "ma_ribbon_bull": [{}, dict(short=10, medium=20, long=50, ma_type=1)],
    "ma_ribbon_bear": [{}, dict(short=10, medium=20, long=50, ma_type=1)],
    "ma_ribbon_turn_bull": [{}, dict(short=10, medium=20, long=50, ma_type=1)],
    "ichimoku_delayed_cross_up": [{}, dict(lookback=6)], "ichimoku_retest_hold": [{}, dict(within=20, touch_pct=1)],
    "ichimoku_extended_above": [{}, dict(pct=10)], "ichimoku_stretched_above_kijun": [{}, dict(pct=6)],
    "ichimoku_stretched_below_kijun": [{}, dict(pct=6)],
    "bb_squeeze_release_up": [{}, dict(squeeze_pct=5, within=5)],
    "vwap_pullback_hold": [{}, dict(bars=10, max_pullback_pct=0.1)],
    "donchian_up_below_mid": [{}, dict(period=55, bars=10)],
    "rsi_pullback_uptrend": [{}, dict(trend=50, period=2, level=10), dict(trend=200, period=3, level=20),
                             dict(trend=50, period=14, level=40)],
    "squeeze_breakout": [{}, dict(within=10), dict(period=14, kc_mult=2)],
    "bb_reversion": [{}, dict(mult=2.5, level=35), dict(period=14, within=5, rsi_period=5, level=30)],
    "macd_cross_below_zero": [{}, dict(fast=5, slow=35, signal=5)],
    "stoch_oversold_cross": [{}, dict(level=20), dict(period=5, smooth=3, level=30)],
    "donchian_adx_breakout": [{}, dict(period=55, level=25), dict(period=10, level=30)],
    "volume_breakout": [{}, dict(lookback=10, mult=2), dict(lookback=55, mult=1.3)],
    "trend_dip_atr": [{}, dict(atr_mult=0.5), dict(fast=10, slow=50, atr_mult=1.5), dict(fast=50, slow=200, atr_mult=2)],
    "higher_low_bounce": [{}, dict(bars=3), dict(bars=10)],
    "oversold_confluence": [{}, dict(need=2), dict(need=4), dict(period=7, need=3)],
    "overbought_confluence": [{}, dict(need=2), dict(need=4), dict(period=7, need=3)],
    "chandelier_exit": [{}, dict(mult=2), dict(lookback=10, mult=1.5), dict(mult=4)],
}
ROUND = {"rsi": (10, 20, 25, 30, 70, 75, 80, 90), "stoch_k": (20, 80), "stoch_d": (20, 80), "stochrsi": (20, 80),
         "williams_r": (-80, -20), "cci": (-100, 100), "mfi": (20, 80), "adx": (20, 25, 40), "bb_pctb": (0, 1)}


def _key(sym: str, tf: str) -> str:
    return f"{sym.upper()}_{tf.replace(':', '-')}"


def split_tf(tf: str) -> tuple:
    """'24h:5m' -> ('24h', '5m'); '5m' -> ('regular', '5m')."""
    return ("24h", tf[4:]) if tf.startswith("24h:") else ("regular", tf)


def _view(data: dict, tf: str) -> tuple:
    """(the bars this chart reads {tf: bars}, base timeframe): for 24h:TF the around-the-clock bars of every
    intraday timeframe (the daily stays daily), exactly what a 24h recipe reads (backtest.view)."""
    sess, base = split_tf(tf)
    return backtest.view(data, sess), base


def tfs_for(data: dict) -> list:
    """The chart's timeframes: every one with enough bars to search, each intraday one also around the clock."""
    need = backtest.WARMUP + 20
    out = []
    for tf in recipes.TFS:
        if len(data.get(tf) or []) >= need:
            out.append(tf)
        if tf != "1d" and len(data.get(f"24h:{tf}") or []) >= need:
            out.append(f"24h:{tf}")
    return out or ["1d"]


def marks_file(sym, tf):
    return DIR / f"{_key(sym, tf)}.marks.json"


def result_file(sym, tf):
    return DIR / f"{_key(sym, tf)}.result.json"


def status_file(sym, tf):
    return DIR / f"{_key(sym, tf)}.status.json"


def _write(f, d):
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, default=str))
    tmp.replace(f)


def _read(f, default):
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return default


# ---------------- the chart and your arrows ----------------

def _bars(sym: str, tf: str) -> tuple[dict, list]:
    """(the chart's view {tf: bars}, its bars)."""
    data, base = _view(backtest.data_for(sym.upper()), tf)
    bars = data.get(base) or []
    if len(bars) < backtest.WARMUP + 20:
        raise ValueError(f"{sym.upper()}: too little {tf} history to search ({len(bars)} bars)")
    return data, bars


def chart(sym: str, tf: str = "1d") -> dict:
    """The bars to draw (every bar, OHLC) and the arrows saved for this ticker and timeframe."""
    sym = sym.upper()
    full = backtest.data_for(sym)
    data, base = _view(full, tf)
    bars = data.get(base) or []
    m = load_marks(sym, tf)
    return {"symbol": sym, "tf": tf, "tfs": tfs_for(full),
            "ext": [i for i, b in enumerate(bars) if b.get("rth") is False],     # pre-market / after-hours / overnight
            "dates": [b["date"] for b in bars], "o": [b["open"] for b in bars], "h": [b["high"] for b in bars],
            "l": [b["low"] for b in bars], "c": [b["close"] for b in bars], "warmup": backtest.WARMUP,
            "buys": m["buys"], "sells": m["sells"], "status": _read(status_file(sym, tf), {}),
            "live": _live_safe(sym, tf),
            "result": _read(result_file(sym, tf), None)}


def _live_safe(sym, tf):
    try:
        return live(sym, tf)
    except Exception:
        return None


def load_marks(sym: str, tf: str) -> dict:
    m = _read(marks_file(sym, tf), {})
    return {"buys": list(m.get("buys") or []), "sells": list(m.get("sells") or [])}


def save_marks(sym: str, tf: str, buys: list, sells: list) -> dict:
    """Save the arrows (bar dates). Each is snapped to a bar of this chart; one arrow per bar and side."""
    _, bars = _bars(sym, tf)
    dates = [b["date"] for b in bars]
    pos = {d: i for i, d in enumerate(dates)}

    def snap(xs):
        out = set()
        for d in xs or []:
            d = str(d)
            if d in pos:
                out.add(d)
            else:                                       # nearest bar by date text (same format)
                import bisect
                k = min(max(bisect.bisect_left(dates, d), 0), len(dates) - 1)
                out.add(dates[k])
        return sorted(out, key=pos.get)
    m = {"buys": snap(buys), "sells": snap(sells), "updated": time.strftime("%Y-%m-%dT%H:%M:%S")}
    _write(marks_file(sym, tf), m)
    return m


# ---------------- the library of conditions ----------------

def _np(xs) -> np.ndarray:
    return np.array([np.nan if v is None else float(v) for v in xs], dtype=float)


def _cmp(a, op, b) -> np.ndarray:
    """recipes._cmp over whole series (None / NaN = False, crosses need the previous bar too)."""
    with np.errstate(invalid="ignore"):
        if op == "<":
            r = a < b
        elif op == ">":
            r = a > b
        else:
            ap = np.r_[np.nan, a[:-1]]
            bp = np.r_[np.nan, b[:-1]] if isinstance(b, np.ndarray) else b
            r = (a > b) & (ap <= bp) if op == "crosses_above" else (a < b) & (ap >= bp)
    r = np.asarray(r, dtype=bool).copy()
    r[:1] = False
    return r


def _sig(x: float) -> float:
    if not x or not np.isfinite(x):
        return 0.0
    return float(f"{x:.3g}")


class Library:
    """Every condition the search may use, each as a true/false array over the chart's bars (base timeframe).
    Each array is exactly what recipes.Multi.check gives at every bar (tests compare them)."""

    def __init__(self, data: dict, base: str):
        self.base = base
        self.ms = backtest.series_for(data, None, base, "regular")
        self.n = len(self.ms.b.bars)
        self.conds, self.arrs, self._seen = [], [], set()
        self._maps = {}

    # where base bar i reads timeframe tf (its last CLOSED bar), -1 = none
    def _map(self, tf):
        if tf not in self._maps:
            self._maps[tf] = np.array([(-1 if (j := self.ms.idx(tf, i)) is None else j) for i in range(self.n)])
        return self._maps[tf]

    def _on_base(self, tf, arr):
        if tf == self.base:
            return arr
        mp = self._map(tf)
        return (mp >= 1) & arr[np.clip(mp, 0, len(arr) - 1)]

    def add(self, cond: dict, arr: np.ndarray) -> bool:
        tf = cond.get("tf") or self.base
        arr = self._on_base(tf, arr)
        k = arr.sum()
        if k < 2 or k > self.n - 2:                     # never / always true: says nothing
            return False
        h = np.packbits(arr).tobytes()
        if h in self._seen:
            return False
        self._seen.add(h)
        self.conds.append(cond)
        self.arrs.append(arr)
        return True

    def S(self, tf):
        return self.ms.S[tf]

    def ind(self, tf, ref) -> np.ndarray:
        return _np(self.S(tf).ind(ref))

    # ---- builders ----
    def compare(self, tf, left, op, right, arr_l=None, arr_r=None):
        a = self.ind(tf, left) if arr_l is None else arr_l
        b = right if not isinstance(right, dict) else (self.ind(tf, right) if arr_r is None else arr_r)
        c = {"block": "compare", "left": left, "op": op, "right": right}
        if tf != self.base:
            c["tf"] = tf
        return self.add(c, _cmp(a, op, b))

    def trend(self, tf, ref, d, n):
        v = self.ind(tf, ref)
        x = np.full(len(v), np.nan)
        x[n:] = v[n:] - v[:-n]
        with np.errstate(invalid="ignore"):
            r = (x > 0) if d == "rising" else (x < 0)
        r[:1] = False
        c = {"block": "trend", "ind": ref, "dir": d, "bars": n}
        if tf != self.base:
            c["tf"] = tf
        return self.add(c, r)

    def named(self, tf, block, **ps):
        c = recipes._cond({"block": block, **ps, **({"tf": tf} if tf != self.base else {})}, self.base)
        S = self.S(tf)
        cc = {k: v for k, v in c.items() if k != "tf"}
        r = np.array([j >= 1 and S.check(cc, j) for j in range(len(S.bars))], dtype=bool)
        return self.add(c, r)

    def within(self, k: int, bars: int):
        """'held at least once in the last `bars` bars' version of condition k (base timeframe only)."""
        c, x = self.conds[k], self.arrs[k].copy()
        x[:1] = False
        cs = np.r_[0, np.cumsum(x)]
        i = np.arange(self.n)
        r = (cs[i + 1] - cs[np.maximum(i + 1 - bars, 0)]) > 0
        return self.add({"block": "within", "bars": bars, "of": c}, r)

    def build(self, filters: bool = True) -> "Library":
        base = self.base
        self._build_tf(base, full=True)
        if filters and base != "1d" and "1d" in self.ms.S:
            self._build_tf("1d", full=False)            # the daily picture as a filter on intraday charts
        return self

    def _build_tf(self, tf, full: bool):
        S = self.S(tf)
        cl = {"ind": "close"}
        n_events = len(self.conds)
        # oscillators against their own levels (thresholds from this ticker's own values)
        osc = [("rsi", [{"period": p} for p in (2, 3, 5, 7, 9, 14, 21)]),
               ("stoch_k", [{"period": 14, "smooth": 3}, {"period": 5, "smooth": 3}, {"period": 21, "smooth": 3}]),
               ("stoch_d", [{"period": 14, "smooth": 3}]), ("stochrsi", [{"period": 14}]),
               ("williams_r", [{"period": 14}, {"period": 7}]), ("cci", [{"period": 20}, {"period": 40}]),
               ("mfi", [{"period": 14}]), ("roc", [{"period": 5}, {"period": 10}, {"period": 20}]),
               ("adx", [{"period": 14}]), ("plus_di", [{"period": 14}]), ("minus_di", [{"period": 14}]),
               ("aroon_up", [{"period": 25}]), ("aroon_down", [{"period": 25}]), ("aroon_osc", [{"period": 25}]),
               ("bb_pctb", [{"period": 20, "mult": 2}]), ("bb_width", [{"period": 20, "mult": 2}]),
               ("cmf", [{"period": 20}]), ("atr_pct", [{"period": 14}]),
               ("macd_hist", [{"fast": 12, "slow": 26, "signal": 9}, {"fast": 5, "slow": 35, "signal": 5}]),
               ("macd", [{"fast": 12, "slow": 26, "signal": 9}]),
               ("rsi_slope", [{"period": 14, "lag": 1}, {"period": 14, "lag": 3}, {"period": 5, "lag": 2}]),
               ("rsi_accel", [{"period": 14, "lag": 2}]),
               ("ichimoku_chikou_gap", [{}]), ("ichimoku_cloud_thickness", [{}]),
               ("ichimoku_kijun_dist", [{}]), ("ichimoku_cloud_dist", [{}]), ("ichimoku_cloud_pos", [{}]),
               ("ichimoku_future_gap", [{}]), ("ttm_momentum", [{"length": 20}]), ("rel_volume", [{"period": 20}]),
               ("ma_slope", [{"ma_type": 1, "period": 20, "lag": 1}, {"ma_type": 0, "period": 50, "lag": 5}]),
               ("macd_slope", [{"fast": 12, "slow": 26, "signal": 9, "lag": 1}]), ("donchian_pos", [{"period": 20}])]
        if tf != "1d":
            osc.append(("vwap_dist", [{}]))
        qs = (5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95) if full else (10, 30, 50, 70, 90)
        for name, plist in osc:
            for p in plist:
                ref = recipes._ref({"ind": name, **p})
                a = self.ind(tf, ref)
                ok = a[np.isfinite(a)]
                if len(ok) < 30:
                    continue
                levels = sorted({_sig(np.percentile(ok, q)) for q in qs} | set(ROUND.get(name, ()) if full else ()))
                if name in ("macd_hist", "macd", "roc", "aroon_osc", "cmf", "cci", "rsi_slope", "rsi_accel",
                            "ichimoku_chikou_gap", "ichimoku_kijun_dist", "ichimoku_future_gap", "ttm_momentum",
                            "ma_slope", "macd_slope", "vwap_dist"):
                    levels = sorted(set(levels) | {0.0})
                for lv in levels:
                    for op in (("<", ">", "crosses_above", "crosses_below") if full else ("<", ">")):
                        self.compare(tf, ref, op, lv, arr_l=a)
        # pairs of lines
        pairs = [({"ind": "macd", "fast": 12, "slow": 26, "signal": 9}, {"ind": "macd_signal", "fast": 12, "slow": 26, "signal": 9}),
                 ({"ind": "plus_di", "period": 14}, {"ind": "minus_di", "period": 14}),
                 ({"ind": "stoch_k", "period": 14, "smooth": 3}, {"ind": "stoch_d", "period": 14, "smooth": 3}),
                 ({"ind": "aroon_up", "period": 25}, {"ind": "aroon_down", "period": 25}),
                 ({"ind": "obv", }, {"ind": "obv_ema", "period": 20}),
                 ({"ind": "ichimoku_tenkan"}, {"ind": "ichimoku_kijun"}),
                 ({"ind": "ichimoku_future_span_a"}, {"ind": "ichimoku_future_span_b"}),
                 ({"ind": "ha_close"}, {"ind": "ha_open"})]
        for f, s in [(5, 20), (9, 21), (12, 26), (20, 50), (50, 200), (10, 30)]:
            pairs.append(({"ind": "ema", "period": f}, {"ind": "ema", "period": s}))
        pairs += [({"ind": "sma", "period": 50}, {"ind": "sma", "period": 200}),
                  ({"ind": "sma", "period": 10}, {"ind": "sma", "period": 50})]
        for l_, r_ in pairs:
            l_, r_ = recipes._ref(l_), recipes._ref(r_)
            a, b = self.ind(tf, l_), self.ind(tf, r_)
            for op in (("<", ">", "crosses_above", "crosses_below") if full else ("<", ">")):
                self.compare(tf, l_, op, r_, arr_l=a, arr_r=b)
        # price against lines and bands
        lines = [{"ind": "sma", "period": p} for p in (5, 10, 20, 50, 100, 200)] + \
                [{"ind": "ema", "period": p} for p in (5, 9, 12, 20, 26, 50, 100, 200)] + \
                [{"ind": "wma", "period": 20}, {"ind": "bb_middle", "period": 20, "mult": 2}, {"ind": "psar"},
                 {"ind": "ichimoku_tenkan"}, {"ind": "ichimoku_kijun"}, {"ind": "ichimoku_span_a"},
                 {"ind": "ichimoku_span_b"}, {"ind": "ichimoku_cloud_top"}, {"ind": "ichimoku_cloud_bottom"}] \
            + ([{"ind": "vwap"}] if tf != "1d" else [])
        bands = [{"ind": "bb_upper", "period": 20, "mult": 2}, {"ind": "bb_lower", "period": 20, "mult": 2},
                 {"ind": "bb_upper", "period": 20, "mult": 2.5}, {"ind": "bb_lower", "period": 20, "mult": 2.5},
                 {"ind": "kc_upper", "period": 20, "mult": 2}, {"ind": "kc_lower", "period": 20, "mult": 2},
                 {"ind": "donchian_high", "period": 20}, {"ind": "donchian_low", "period": 20},
                 {"ind": "donchian_high", "period": 55}, {"ind": "donchian_low", "period": 55}]
        c_arr = self.ind(tf, cl)
        lo_arr, hi_arr = self.ind(tf, {"ind": "low"}), self.ind(tf, {"ind": "high"})
        for r in lines + bands:
            r = recipes._ref(r)
            b = self.ind(tf, r)
            for op in (("<", ">", "crosses_above", "crosses_below") if full else ("<", ">")):
                self.compare(tf, cl, op, r, arr_l=c_arr, arr_r=b)
            if full and r in [recipes._ref(x) for x in bands]:      # wicks through a band
                self.compare(tf, {"ind": "low"}, "<", r, arr_l=lo_arr, arr_r=b)
                self.compare(tf, {"ind": "high"}, ">", r, arr_l=hi_arr, arr_r=b)
        if full:                                        # stretched away from an average
            for p in (10, 20, 50, 200):
                for sc, op in ((0.85, "<"), (0.9, "<"), (0.95, "<"), (1.05, ">"), (1.1, ">"), (1.2, ">")):
                    r = recipes._ref({"ind": "sma", "period": p, "scale": sc})
                    self.compare(tf, cl, op, r, arr_l=c_arr)
            v = self.ind(tf, {"ind": "volume"})
            for sc in (0.5, 0.75, 1.5, 2.0):
                r = recipes._ref({"ind": "volume_sma", "period": 20, "scale": sc})
                self.compare(tf, {"ind": "volume"}, ">" if sc > 1 else "<", r, arr_l=v)
        # supertrend direction
        for p, m in ((10, 3.0), (7, 2.0), (14, 3.0), (10, 1.5)):
            r = recipes._ref({"ind": "supertrend", "period": p, "mult": m})
            a = self.ind(tf, r)
            for op in (("<", ">", "crosses_above", "crosses_below") if full else ("<", ">")):
                self.compare(tf, r, op, 0, arr_l=a)
        # rising / falling
        for r in ([cl, {"ind": "ema", "period": 20}, {"ind": "ema", "period": 50}, {"ind": "sma", "period": 200},
                   {"ind": "rsi", "period": 14}, {"ind": "macd_hist", "fast": 12, "slow": 26, "signal": 9},
                   {"ind": "obv"}, {"ind": "adx", "period": 14}, {"ind": "obv_ema", "period": 20},
                   {"ind": "atr_pct", "period": 14}, {"ind": "cmf", "period": 20}]):
            r = recipes._ref(r)
            for d in ("rising", "falling"):
                for n in ((1, 2, 3, 5, 10) if full else (3, 5)):
                    self.trend(tf, r, d, n)
        # the named setups (price patterns)
        named = [("dip_from_high", dict(lookback=20, min_pct=3, max_pct=8)),
                 ("dip_from_high", dict(lookback=20, min_pct=5, max_pct=15)),
                 ("dip_from_high", dict(lookback=20, min_pct=10, max_pct=30)),
                 ("dip_from_high", dict(lookback=60, min_pct=15, max_pct=40)),
                 ("close_above_prior_high", {}), ("breakout_high", dict(lookback=20)),
                 ("breakout_high", dict(lookback=55)), ("breakdown_low", dict(lookback=20)),
                 ("breakdown_low", dict(lookback=55)), ("gap_down", dict(min_pct=1)), ("gap_down", dict(min_pct=3)),
                 ("gap_up", dict(min_pct=1)), ("gap_up", dict(min_pct=3)), ("down_days", dict(days=2)),
                 ("down_days", dict(days=3)), ("down_days", dict(days=4)), ("up_days", dict(days=2)),
                 ("up_days", dict(days=3)), ("up_days", dict(days=4)), ("inside_day", {}),
                 ("return_over", dict(days=5, min_pct=5)), ("return_over", dict(days=20, min_pct=10)),
                 ("return_under", dict(days=5, max_pct=-5)), ("return_under", dict(days=20, max_pct=-10)),
                 ("pullback_to_ema", dict(period=20, within_pct=1)), ("pullback_to_ema", dict(period=50, within_pct=1)),
                 ("fox_dip", dict(dip_pct=5)), ("fox_breakout", {}), ("fox_pullback", {}), ("fox_reversal", {})]
        for b, ps in (named if full else named[:4] + named[20:24]):
            try:
                self.named(tf, b, **ps)
            except Exception:
                pass
        # the compound setups, each at a few tunes (on the daily filter: their defaults only)
        for b, tunes in COMPOUND_TUNES.items():
            for ps in (tunes if full else tunes[:1]):
                try:
                    self.named(tf, b, **ps)
                except Exception:
                    pass
        # events (crosses, patterns) that happened in the last few bars
        if full:
            for k in range(n_events, len(self.conds)):
                c = self.conds[k]
                if c.get("op") in ("crosses_above", "crosses_below") or c["block"] in (
                        "gap_down", "gap_up", "breakout_high", "breakdown_low", "fox_dip", "fox_breakout",
                        "fox_reversal", "inside_day"):
                    for w in (3, 5):
                        self.within(k, w)
        return self

    def matrix(self) -> np.ndarray:
        return np.vstack(self.arrs) if self.arrs else np.zeros((0, self.n), dtype=bool)


def text(c: dict) -> str:
    return recipes._cond_text(c)


# ---------------- scoring ----------------

class Target:
    """Your arrows on one side, as the windows of bars whose signal would fill near them."""

    def __init__(self, idx: list, n: int, tol: int, lo: int, hi: int, ignore=None):
        """ignore: bars (signal bars) where a signal that hits no arrow is not a miss (you were already in, or
        already out)."""
        self.idx = sorted(i for i in idx if lo <= i < hi + 1)
        self.n, self.tol, self.lo, self.hi = n, tol, lo, hi
        # a signal at bar e fills at e+1; it hits arrow a when |e + 1 - a| <= tol
        self.los = np.array([max(a - 1 - tol, 0) for a in self.idx], dtype=int)
        self.his = np.array([min(a - 1 + tol, n - 1) for a in self.idx], dtype=int)
        w = np.zeros(n, dtype=bool)
        for l_, h_ in zip(self.los, self.his):
            w[l_:h_ + 1] = True
        self.W = w
        d = np.full(n, 10 ** 6)                          # distance (bars) from each signal bar to the nearest arrow
        for a in self.idx:
            d = np.minimum(d, np.abs(np.arange(n) + 1 - a))
        self.D = np.where(w, d, 0).astype(np.int32)
        self.C = w | ~(ignore if ignore is not None else np.zeros(n, dtype=bool))   # signals that count

    def score(self, X: np.ndarray) -> tuple:
        """X: rows of signals (bool, bars). Returns (match F1, recall, precision, signals, mean distance)."""
        if not self.idx:
            z = np.zeros(len(X))
            return z, z, z, z, z
        E = X.copy()
        E[:, 1:] &= ~X[:, :-1]                           # a signal starts (the buy happens once)
        E[:, :self.lo] = False
        E[:, self.hi + 1:] = False
        tot = (E & self.C).sum(1)
        good = (E & self.W).sum(1)
        cs = np.zeros((len(X), self.n + 1), dtype=np.int32)
        np.cumsum(E, axis=1, out=cs[:, 1:])
        caught = ((cs[:, self.his + 1] - cs[:, self.los]) > 0).sum(1)
        rec = caught / len(self.idx)
        prec = np.divide(good, tot, out=np.zeros(len(X)), where=tot > 0)
        f = np.divide(2 * prec * rec, prec + rec, out=np.zeros(len(X)), where=(prec + rec) > 0)
        dist = np.divide((E * self.D).sum(1), good, out=np.zeros(len(X)), where=good > 0)
        return f, rec, prec, tot, dist


def holding(buys: list, sells: list, n: int, tol: int) -> np.ndarray:
    """Bars (as signal bars: the fill is the next bar) when your arrows have you holding: from a ▲ until the next ▼.
    Without sells, never."""
    h = np.zeros(n, dtype=bool)
    if not sells:
        return h
    ev = sorted([(a, 1) for a in buys] + [(a, 0) for a in sells])
    inside, start = False, 0
    for a, is_buy in ev:
        if is_buy and not inside:
            inside, start = True, a
        elif not is_buy and inside:
            h[max(start + tol, 0):max(a - 1 - tol, 0)] = True
            inside = False
    if inside:
        h[start + tol:] = True
    return h


def _signal(A, combo) -> np.ndarray:
    x = A[combo[0]].copy()
    for k in combo[1:]:
        x &= A[k]
    return x


def _distinct(rows, A, lo, hi, n_out):
    """The best rows, one per distinct set of signals (the simplest of identical ones comes first by rank)."""
    out, seen = [], set()
    for r in rows:
        x = _signal(A, r[0])[lo:hi + 1]
        e = x & ~np.r_[False, x[:-1]]
        h = np.packbits(e).tobytes()
        if h in seen:
            continue
        seen.add(h)
        out.append(r)
        if len(out) >= n_out:
            break
    return out


def _f_beta(rec, prec, beta=2.0):
    b2 = beta * beta
    return np.divide((1 + b2) * prec * rec, b2 * prec + rec, out=np.zeros_like(rec, dtype=float),
                     where=(b2 * prec + rec) > 0)


# ---------------- the search (all cores) ----------------

_G = {}                                                  # shared with the worker processes (fork)


def _work(task):
    """One unit: a seed combination ANDed with every condition after its last member."""
    A, T = _G["A"], _G["T"]
    combo = task
    base = A[combo[0]].copy()
    for k in combo[1:]:
        base &= A[k]
    start = combo[-1] + 1
    if start >= len(A):
        return 0, []
    X = A[start:] & base
    f, rec, prec, tot, dist = T.score(X)
    f2 = _f_beta(rec, prec)
    keep = _G["keep"]
    out = []
    for arr, key in ((f, "f"), (f2, "f2")):
        idx = np.argpartition(-arr, min(keep, len(arr) - 1))[:keep] if len(arr) > keep else np.arange(len(arr))
        for i in idx:
            if f2[i] <= 0:
                continue
            out.append((tuple(combo) + (start + int(i),), float(f[i]), float(rec[i]), float(prec[i]),
                        int(tot[i]), float(dist[i]), float(f2[i])))
    return len(X), out


class Board:
    """The best combinations found so far for one side (by match, and by recall-leaning F2 to extend)."""

    def __init__(self, keep=TOP_KEEP):
        self.keep, self.rows = keep, {}

    def add(self, rows):
        for r in rows:
            self.rows[r[0]] = r
        if len(self.rows) > self.keep * 4:
            self.trim()

    def trim(self):
        by_f = sorted(self.rows.values(), key=self.rank)[:self.keep]
        by_f2 = sorted(self.rows.values(), key=lambda r: -r[6])[:self.keep]
        self.rows = {r[0]: r for r in by_f + by_f2}

    @staticmethod
    def rank(r):
        return (-round(r[1] - SIMPLER * (len(r[0]) - 1), 3), len(r[0]), r[5])

    def best(self, n):
        return sorted(self.rows.values(), key=self.rank)[:n]

    def seeds(self, depth, n):
        rows = [r for r in self.rows.values() if len(r[0]) == depth]
        return [r[0] for r in sorted(rows, key=lambda r: -r[6])[:n]]


def _search_side(lib_A, T, budget_s, progress, side) -> tuple:
    """Every single condition, every pair, then the best pairs / triples extended by every condition."""
    import multiprocessing as mp
    t0 = time.time()
    M = len(lib_A)
    board = Board()
    tested = 0
    f, rec, prec, tot, dist = T.score(lib_A)                 # singles
    f2 = _f_beta(rec, prec)
    board.add([((i,), float(f[i]), float(rec[i]), float(prec[i]), int(tot[i]), float(dist[i]), float(f2[i]))
               for i in range(M) if f2[i] > 0])
    tested += M
    progress(side, "singles", tested, board)
    _G.update(A=lib_A, T=T, keep=8)
    procs = max(1, min(os.cpu_count() or 2, 32) - 1)
    ctx = mp.get_context("fork")
    extended = set()
    n_seed = max(50, min(2000, int(4e8 / max(1, M * T.n))))
    names = {1: "pairs", 2: "triples", 3: "quads"}
    out_of_time = lambda: time.time() - t0 > budget_s
    with ctx.Pool(procs) as pool:
        rnd = 0
        while not out_of_time():
            grew = False
            for depth in range(1, MAX_DEPTH):            # grow combinations of `depth` conditions by one more
                if depth == 1:
                    seeds = [(i,) for i in range(M - 1)] if rnd == 0 else []
                else:
                    seeds = [s for s in board.seeds(depth, n_seed) if s not in extended]
                if not seeds:
                    continue
                grew = True
                extended.update(seeds)
                last = 0
                for n_, rows in pool.imap_unordered(_work, seeds, chunksize=4):
                    tested += n_
                    board.add(rows)
                    if time.time() - last > 1.0:
                        last = time.time()
                        progress(side, names[depth] + (f" (round {rnd + 1})" if rnd else ""), tested, board)
                    if out_of_time():
                        pool.terminate()
                        break
                board.trim()
                progress(side, names[depth], tested, board)
                if out_of_time():
                    break
            if not grew:
                break
            rnd += 1
            n_seed *= 2                                  # time left: widen the beam and go again
    return board, tested, time.time() - t0


# ---------------- whole strategies from the best rules ----------------

def _cond_of(lib, combo) -> list:
    return [lib.conds[k] for k in combo]


def _recipe(lib, buy, sell, tf) -> dict:
    sess, base = split_tf(tf)
    entry = _cond_of(lib, buy)
    if sell:
        cs = _cond_of(lib, sell)
        ex = {"exit_on": [cs[0] if len(cs) == 1 else {"block": "all", "of": cs}]}
    else:
        ex = {"trail_pct": 5}
    return recipes.validate({"name": "treasure map", "tf": base, "entry": entry, "exit": ex,
                             **({"session": "24h", "hours": "24h"} if sess == "24h" else {})})


def _trade_match(idx_list, T: Target, lo, hi):
    """How well the replay's real fills (bar indices) match the arrows in [lo, hi]."""
    if not T.idx:
        return None
    xs = [i for i in idx_list if lo <= i <= hi]
    arrows = [a for a in T.idx if lo <= a <= hi]
    if not arrows:
        return None
    hit = sum(1 for a in arrows if any(abs(x - a) <= T.tol for x in xs))
    good = sum(1 for x in xs if any(abs(x - a) <= T.tol for a in arrows))
    rec = hit / len(arrows)
    prec = good / len(xs) if xs else 0.0
    f = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"match": round(f, 3), "hit": hit, "arrows": len(arrows), "trades": len(xs), "on_target": good}


def _row(lib, r, Ttest=None, A=None) -> dict:
    out = {"rules": [text(c) for c in _cond_of(lib, r[0])], "conds": _cond_of(lib, r[0]),
           "match": round(r[1], 3), "recall": round(r[2], 3), "precision": round(r[3], 3), "signals": r[4],
           "avg_off": round(r[5], 2)}
    if Ttest is not None and Ttest.idx and A is not None:
        x = A[r[0][0]].copy()
        for k in r[0][1:]:
            x &= A[k]
        f, rec, prec, tot, _ = Ttest.score(x[None, :])
        out["test"] = {"match": round(float(f[0]), 3), "hit": int(round(rec[0] * len(Ttest.idx))),
                       "arrows": len(Ttest.idx)}
    return out


def search(sym: str, tf: str = "1d", budget_s: float | None = None, tol: int | None = None, log=print) -> dict:
    sym = sym.upper()
    budget_s = float(budget_s or SPEC["budget_s"])
    tol = int(SPEC["tol"] if tol is None else tol)
    t_all = time.time()
    st_f = status_file(sym, tf)
    _write(st_f, {"state": "running", "stage": "building the library", "started": time.time(), "budget_s": budget_s})
    try:
        res = _search(sym, tf, budget_s, tol, st_f, log)
    except Exception as e:
        _write(st_f, {"state": "failed", "error": f"{type(e).__name__}: {e}", "ended": time.time()})
        raise
    res["seconds"] = round(time.time() - t_all, 1)
    _write(result_file(sym, tf), res)
    _write(st_f, {"state": "done", "ended": time.time(), "tested": res["tested"], "seconds": res["seconds"],
                  "rate": res["rate"]})
    return res


def _search(sym, tf, budget_s, tol, st_f, log) -> dict:
    data, bars = _bars(sym, tf)
    m = load_marks(sym, tf)
    pos = {b["date"]: i for i, b in enumerate(bars)}
    bi = sorted(pos[d] for d in m["buys"] if d in pos)
    si = sorted(pos[d] for d in m["sells"] if d in pos)
    if len(bi) < 3:
        raise ValueError("mark at least 3 buys ▲ (and ideally the sells ▼) on the chart first")
    n = len(bars)
    W0 = backtest.WARMUP
    early = [a for a in bi + si if a < W0 + 1]
    allm = sorted(a for a in bi + si if a >= W0 + 1)
    if not allm:
        raise ValueError(f"the arrows are all in the first {W0} bars, which the indicators need to warm up")
    margin = max(10, 3 * tol)
    lo, hi = max(W0, allm[0] - margin), min(n - 2, allm[-1] + margin)
    hold = len(allm) >= 6
    split = allm[int(len(allm) * 0.75)] - tol if hold else hi + 1     # the latest quarter of arrows is held out
    split = max(split, lo + 1)
    sess, base = split_tf(tf)
    lib = Library(data, base).build()
    A = lib.matrix()
    log(f"library: {len(lib.conds)} conditions on {n} {tf} bars; judging {bars[lo]['date']} → {bars[hi]['date']}")
    sides = {"buy": bi, "sell": si}
    out = {"symbol": sym, "tf": tf, "tol": tol, "library": len(lib.conds), "bars": n, "from": bars[lo]["date"],
           "to": bars[hi]["date"], "holdout_from": bars[split]["date"] if hold and split <= hi else None,
           "budget_s": budget_s, "ignored_early": len(early), "buys": len(bi), "sells": len(si)}
    stat = {"tested": 0, "t0": time.time()}
    best_now = {}

    def progress(side, stage, tested, board):
        b = board.best(3)
        best_now[side] = [{"rules": [text(lib.conds[k]) for k in r[0]], "match": round(r[1], 3)} for r in b]
        _write(st_f, {"state": "running", "side": side, "stage": stage, "tested": stat["tested"] + tested,
                      "rate": round((stat["tested"] + tested) / max(0.1, time.time() - stat["t0"])),
                      "library": len(lib.conds), "best": best_now, "budget_s": budget_s,
                      "elapsed": round(time.time() - stat["t0"], 1)})

    hold_mask = holding(bi, si, n, tol)
    ignore = {"buy": hold_mask, "sell": ~hold_mask if si else None}
    boards = {}
    share = {"buy": 0.6, "sell": 0.4} if si else {"buy": 1.0}
    for side, share_ in share.items():
        idx = sides[side]
        if not idx:
            continue
        Ttr = Target(idx, n, tol, lo, min(hi, split - 1), ignore[side])
        board, tested, secs = _search_side(A, Ttr, budget_s * share_, progress, side)
        stat["tested"] += tested
        boards[side] = (board, Target(idx, n, tol, split, hi, ignore[side]) if hold else None)
        log(f"{side}: {tested:,} combinations in {secs:.0f}s")
    out["tested"] = stat["tested"]
    out["rate"] = round(stat["tested"] / max(0.1, time.time() - stat["t0"]))
    for side, (board, Tte) in boards.items():
        out[f"{side}_rules"] = [_row(lib, r, Tte, A) for r in _distinct(board.best(400), A, lo, hi, 25)]
    # whole strategies: the best buy rules x the best sell rules, replayed with the Oath
    _write(st_f, {"state": "running", "stage": "replaying the best as whole strategies", "tested": out["tested"],
                  "rate": out["rate"], "best": best_now, "library": len(lib.conds)})
    st = backtest.settings()
    hours = st.get("trade_hours", "regular") if sess == "24h" else "regular"
    # the replay: 24h fits trade outside regular hours as far as Control allows (the same as the Fox's items)
    rep_ms = lib.ms if hours == "regular" else backtest.series_for(backtest.data_for(sym), "24h", base, hours)
    out["hours"] = hours
    buys = [r[0] for r in _distinct(boards["buy"][0].best(400), A, lo, hi, FINAL_BUYS)]
    sells = [r[0] for r in _distinct(boards["sell"][0].best(400), A, lo, hi, FINAL_SELLS)] if "sell" in boards else [None]
    Tb, Ts = Target(bi, n, tol, lo, hi), Target(si, n, tol, lo, hi)
    finals = []
    for b in buys:
        for s in sells:
            try:
                rec = _recipe(lib, b, s, tf)
            except ValueError:
                continue
            mres = backtest.run(rec, None, start=W0, oath=st["oath"], min_lock_pct=st["min_lock_pct"],
                                cost_bps=st["cost_bps"], series=rep_ms, ext_cost_bps=st.get("ext_cost_bps", 0.0))
            ins = [t["i_in"] for t in mres["trade_list"]]
            outs = [t["i_out"] for t in mres["trade_list"]]
            mb_tr, ms_tr = _trade_match(ins, Tb, lo, split - 1), _trade_match(outs, Ts, lo, split - 1)
            mb_te = _trade_match(ins, Tb, split, hi) if hold else None
            ms_te = _trade_match(outs, Ts, split, hi) if hold else None
            parts = [x["match"] for x in (mb_tr, ms_tr) if x]
            tparts = [x["match"] for x in (mb_te, ms_te) if x]
            finals.append({"recipe": rec, "rules": recipes.describe(rec),
                           "match": round(sum(parts) / len(parts), 3) if parts else 0.0,
                           "test_match": round(sum(tparts) / len(tparts), 3) if tparts else None,
                           "buys": mb_tr, "sells": ms_tr, "buys_test": mb_te, "sells_test": ms_te,
                           "trades": mres["trades"], "win_rate": mres["win_rate"],
                           "total_return_pct": mres["total_return_pct"], "buy_hold_pct": mres["buy_hold_pct"],
                           "max_drawdown_pct": mres["max_drawdown_pct"], "open": mres["open"],
                           "marks": [{"i": t["i_in"], "kind": "buy"} for t in mres["trade_list"]]
                           + [{"i": t["i_out"], "kind": "sell"} for t in mres["trade_list"]]
                           + ([{"i": mres["open"] and lib.ms.b.d.index(mres["open"]["in"]), "kind": "buy"}]
                              if mres["open"] else [])})
    def n_conds(x):
        e = x["recipe"]["exit"].get("exit_on") or []
        return len(x["recipe"]["entry"]) + sum(len(c.get("of", [c])) for c in e)
    finals.sort(key=lambda x: (-round(x["match"] - SIMPLER / 2 * n_conds(x), 3), -(x["test_match"] or 0), n_conds(x)))
    seen, keep = set(), []
    for x in finals:                                     # one per distinct set of trades
        k = json.dumps(sorted((m["i"] or 0, m["kind"]) for m in x["marks"]))
        if k not in seen:
            seen.add(k)
            keep.append(x)
    out["strategies"] = keep[:25]
    return out


# ---------------- live feedback while you mark (both apps call this after every arrow) ----------------

_LIB = {}                                                 # (sym, tf, bars, last date) -> (Library, matrix)


def _library(sym: str, tf: str, data: dict) -> tuple:
    base = split_tf(tf)[1]
    bars = data[base]
    k = (sym, tf, len(bars), bars[-1]["date"])
    if k not in _LIB:
        _LIB.clear()
        lib = Library(data, base).build()
        _LIB[k] = (lib, lib.matrix())
    return _LIB[k]


def trades_of(bars: list, bi: list, si: list, cost_bps: float = 5.0, min_lock_pct: float = 0.5) -> dict:
    """Your arrows as trades: each ▲ opens (when out), the next ▼ closes it; filled at the arrow bar's open (as the
    search and the backtester read an arrow), costs on both sides. A ▲ while holding / a ▼ while out is unused."""
    k = cost_bps / 10000
    ev = sorted([(i, "buy") for i in bi] + [(i, "sell") for i in si])
    out, cur, unused = [], None, 0
    for i, kind in ev:
        if kind == "buy" and cur is None:
            cur = i
        elif kind == "sell" and cur is not None:
            pin, pout = bars[cur]["open"], bars[i]["open"]
            ret = (pout * (1 - k)) / (pin * (1 + k)) - 1
            out.append({"i_in": cur, "i_out": i, "in": bars[cur]["date"], "out": bars[i]["date"], "px_in": round(pin, 4),
                        "px_out": round(pout, 4), "ret_pct": round(ret * 100, 2), "bars": i - cur,
                        "below_cost": pout < pin * (1 + min_lock_pct / 100)})
            cur = None
        else:
            unused += 1
    open_ = None
    if cur is not None:
        pin, last = bars[cur]["open"], bars[-1]["close"]
        open_ = {"i_in": cur, "in": bars[cur]["date"], "px_in": round(pin, 4), "bars": len(bars) - 1 - cur,
                 "unrealized_pct": round(((last * (1 - k)) / (pin * (1 + k)) - 1) * 100, 2)}
    rets = [x["ret_pct"] for x in out]
    eq = 1.0
    for r in rets:
        eq *= 1 + r / 100
    if open_:
        eq_open = eq * (1 + open_["unrealized_pct"] / 100)
    first = min([x["i_in"] for x in out] + ([open_["i_in"]] if open_ else []), default=None)
    end = (len(bars) - 1) if open_ else max([x["i_out"] for x in out], default=None)
    bh = round((bars[end]["open" if not open_ else "close"] / bars[first]["open"] - 1) * 100, 2) \
        if first is not None and end is not None else None
    return {"trades": out, "open": open_, "count": len(out), "unused": unused,
            "wins": sum(1 for r in rets if r > 0), "win_rate": round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1) if rets else None,
            "avg_pct": round(sum(rets) / len(rets), 2) if rets else None, "sum_pct": round(sum(rets), 2),
            "compound_pct": round((eq - 1) * 100, 2), "with_open_pct": round((eq_open - 1) * 100, 2) if open_ else None,
            "best_pct": max(rets) if rets else None, "worst_pct": min(rets) if rets else None,
            "below_cost": sum(1 for x in out if x["below_cost"]),
            "avg_bars": round(sum(x["bars"] for x in out) / len(out), 1) if out else None,
            "buy_hold_pct": bh, "from": bars[first]["date"] if first is not None else None,
            "to": bars[end]["date"] if end is not None else None}


def _quick(A, T, n_seed=40, n_partner=400, top=5) -> list:
    """The best single conditions, and pairs of the most promising ones: a fast first look (well under a second)."""
    f, rec, prec, tot, dist = T.score(A)
    f2 = _f_beta(rec, prec)
    rows = [((i,), float(f[i]), float(rec[i]), float(prec[i]), int(tot[i]), float(dist[i]), float(f2[i]))
            for i in range(len(A)) if f2[i] > 0]
    order = np.argsort(-f2)
    seeds, partners = order[:n_seed], np.sort(order[:n_partner])
    P = A[partners]
    for s in seeds:
        X = P & A[s]
        pf, prec_r, pp, pt, pd = T.score(X)
        for j in np.argsort(-pf)[:3]:
            c = tuple(sorted((int(s), int(partners[j]))))
            if c[0] != c[1] and pf[j] > 0:
                rows.append((c, float(pf[j]), float(prec_r[j]), float(pp[j]), int(pt[j]), float(pd[j]), 0.0))
    rows.sort(key=Board.rank)
    out, seen = [], set()
    for r in rows:
        if r[0] in seen:
            continue
        seen.add(r[0])
        out.append(r)
        if len(out) >= top:
            break
    return out


def live(sym: str, tf: str, buys: list | None = None, sells: list | None = None, tol: int | None = None) -> dict:
    """What your arrows are worth (as trades), and which conditions already match them. buys / sells: bar dates
    (default: the saved arrows)."""
    sym = sym.upper()
    tol = int(SPEC["tol"] if tol is None else tol)
    data, bars = _bars(sym, tf)
    if buys is None or sells is None:
        m = load_marks(sym, tf)
        buys, sells = m["buys"], m["sells"]
    pos = {b["date"]: i for i, b in enumerate(bars)}
    bi = sorted(pos[d] for d in buys if d in pos)
    si = sorted(pos[d] for d in sells if d in pos)
    st = backtest.settings()
    out = {"symbol": sym, "tf": tf, "tol": tol,
           "outcome": trades_of(bars, bi, si, st.get("cost_bps", 5.0), st.get("min_lock_pct", 0.5))}
    n, W0 = len(bars), backtest.WARMUP
    allm = sorted(a for a in bi + si if a >= W0 + 1)
    if not allm or not bi:
        return out
    margin = max(10, 3 * tol)
    lo, hi = max(W0, allm[0] - margin), min(n - 2, allm[-1] + margin)
    lib, A = _library(sym, tf, data)
    hm = holding(bi, si, n, tol)
    for side, idx, ign in (("buy", bi, hm), ("sell", si, ~hm if si else None)):
        if len([a for a in idx if a >= W0 + 1]) < 2:
            continue
        T = Target(idx, n, tol, lo, hi, ign)
        out[f"{side}_fit"] = [{"rules": [text(lib.conds[k]) for k in r[0]], "match": round(r[1], 3),
                               "hit": int(round(r[2] * len(T.idx))), "arrows": len(T.idx), "signals": r[4]}
                              for r in _quick(A, T)]
    return out


def save(sym: str, tf: str, rank: int, by: str = "user", hand_to_warden: bool = True) -> dict:
    """Save strategy #rank (1 = best) of the last search as a lab run (L-...) and (hand_to_warden) send it to the
    Warden's chat as the user's request to name it and hand it to the Fox as a blueprint (`workshop propose`), so the
    Fox forges it as a new enchanted item. rec["warden"] says what happened to that hand-off."""
    from dreadfox import workshop
    res = _read(result_file(sym, tf), None)
    if not res or not res.get("strategies"):
        raise ValueError("no search results yet for this ticker and timeframe")
    if not 1 <= rank <= len(res["strategies"]):
        raise ValueError(f"pick 1..{len(res['strategies'])}")
    s = res["strategies"][rank - 1]
    sym = sym.upper()
    workshop.log_event("treasure", sym, f"saved Treasure Map fit #{rank} (match {s['match']}): {s['rules']}", by=by)
    rec = workshop._lab_save(sym, {"recipe": s["recipe"], "tf": split_tf(tf)[1], "families": ["treasure map"],
                                   "style": "treasure", "evaluated": res.get("tested", 1)}, by, backtest.data_for(sym))
    if hand_to_warden:
        try:
            rec["warden"] = to_warden(rec, s, res)
        except Exception as e:                           # the lab run is saved either way
            rec["warden"] = f"not sent to the Warden ({type(e).__name__}: {e})"
    return rec


def to_warden(rec: dict, s: dict, res: dict) -> str:
    """Post the saved fit in the Warden's chat as the user's request: name it, hand it to the Fox."""
    from dreadfox import warden_chat
    hrs = (" around-the-clock (pre-market, after-hours and overnight candles; it may trade outside regular hours)"
           if (rec.get("recipe") or {}).get("session") == "24h" else "")
    msg = (f"I drew my trades on the {rec['symbol']} {rec.get('tf') or '1d'}{hrs} chart with the Treasure Map, and the "
           f"search's best fit is saved as lab run {rec['id']} (matches my arrows {round(100 * s['match'])}%, "
           f"{res.get('tested', 0):,} combinations tried).\n\nRules: {rec.get('rules')}\n"
           f"Backtest: score {rec.get('score')} (out-of-sample {rec.get('oos')}), {rec.get('trades')} trades, vs the "
           f"champion's {rec.get('champion_score')}.\n\n"
           f"Please give it a good name and hand it to the Fox now with `workshop propose {rec['id']} \"<Name>\" "
           "\"<explanation>\"` (I agree), so he forges it as a new enchanted item. Tell me the name, and anything "
           "you notice about the pattern.")
    warden_chat.send(msg)
    return "sent to the Warden: he names it and hands it to the Fox to forge (see the Warden chat)"


def saved_message(rec: dict) -> str:
    """What both apps say after Save."""
    return (f"Saved as lab run {rec['id']}: score {rec['score']} vs the champion's {rec['champion_score']} ("
            + ("BEATS the champion" if rec["beats"] else "the champion holds") + "). "
            + (rec.get("warden") or "") + ".")


def start(sym: str, tf: str = "1d", budget_s: float | None = None, tol: int | None = None) -> dict:
    """Start a search in its own process (so it can use every core); progress goes to the status file."""
    import subprocess
    sym = sym.upper()
    st = _read(status_file(sym, tf), {})
    if st.get("state") == "running" and time.time() - st.get("started", st.get("t", 0)) < 3600 and _alive(st.get("pid")):
        raise ValueError("a search is already running for this chart")
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    py = sys.executable
    args = [py, "-m", "dreadfox.treasure", "search", sym, tf, "--budget", str(int(budget_s or SPEC["budget_s"])),
            "--tol", str(int(SPEC["tol"] if tol is None else tol))]
    DIR.mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen(args, cwd=str(root), stdout=open(DIR / f"{_key(sym, tf)}.log", "w"),
                         stderr=subprocess.STDOUT, start_new_session=True)
    _write(status_file(sym, tf), {"state": "running", "stage": "starting", "started": time.time(), "pid": p.pid,
                                  "budget_s": budget_s or SPEC["budget_s"]})
    return {"ok": True, "pid": p.pid}


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (TypeError, ValueError, OSError):
        return False


def status(sym: str, tf: str) -> dict:
    st = _read(status_file(sym, tf), {})
    if st.get("state") == "running" and st.get("pid") and not _alive(st["pid"]):
        st = {**st, "state": "failed", "error": "the search stopped unexpectedly (see state/treasure/*.log)"}
    return st


def main(argv):
    if argv[:1] == ["search"] and len(argv) >= 2:
        sym, tf = argv[1], (argv[2] if len(argv) > 2 and not argv[2].startswith("--") else "1d")
        b = float(argv[argv.index("--budget") + 1]) if "--budget" in argv else None
        t = int(argv[argv.index("--tol") + 1]) if "--tol" in argv else None
        res = search(sym, tf, b, t)
        print(f"{res['tested']:,} combinations in {res['seconds']}s ({res['rate']:,}/s), library {res['library']}")
        for k, s in enumerate(res["strategies"][:10], 1):
            print(f"#{k} match {s['match']} (held-out {s['test_match']}) return {s['total_return_pct']}% "
                  f"trades {s['trades']}: {s['rules']}")
        return 0
    if argv[:1] == ["show"] and len(argv) >= 2:
        print(json.dumps(_read(result_file(argv[1], argv[2] if len(argv) > 2 else "1d"), {}), indent=1)[:20000])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
