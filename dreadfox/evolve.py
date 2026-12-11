"""Evolution engine: from a chosen set of indicator families, breed the best strategy for one ticker.

The Warden picks the families (e.g. rsi + bollinger + adx) and the timeframes (e.g. trade 10m bars,
filter with 1d). This engine then:
  1. builds a random population of recipes from those families (thresholds, periods, crosses,
     coarser-timeframe filters, exits), seeded with the best recipes of earlier nights;
  2. scores each on the in-sample part of history (the held-out last 30% is never used for breeding);
  3. keeps the fittest (elitism + tournament selection), crosses them over and mutates them;
  4. repeats until no improvement for `patience` generations (or the time budget runs out);
  5. picks the winner among the final fittest by its OUT-OF-SAMPLE result (natural selection on
     unseen data guards against curve fitting).

  .venv/bin/python -m dreadfox.evolve SYM rsi,bollinger [--tf 1h] [--filter 1d] [--style uptrend_swing]

Styles: free (any mix) or uptrend_swing (a long-term uptrend filter + buy oversold dips + sell overbought
spikes, repeated while the trend holds; mutations keep each condition in its role), or multi_tf (a council of 2-3
timeframes from the trading timeframe and coarser ones: each timeframe has its own 1-3 rules of any kind, and the
strategy buys when all timeframes agree or, with "agree": 2, any two of three; mutation adds, drops or moves whole
timeframes, adds or drops rules within one, and flips the vote; crossover passes each timeframe's rules on whole).

Multi-timeframe plans: families written fam@tf (e.g. ma@1d,macd@1h,rsi@5m) pin which indicator reads which
timeframe; the strategy trades the finest one. Without a plan, multi_tf pairs any family with any of the timeframes.
"""
import json
import random
import sys
import time

from dreadfox import backtest, recipes, ta

FAMILIES = {
    "rsi": "RSI oversold/overbought, level crosses, and its derivative (slope, acceleration)", "stochastic": "Stochastic %K/%D",
    "stochrsi": "Stochastic RSI", "williams": "Williams %R", "cci": "Commodity Channel Index",
    "mfi": "Money Flow Index (volume-weighted RSI)", "roc": "Rate of change / momentum",
    "adx": "ADX trend strength and +DI/-DI", "aroon": "Aroon up/down/oscillator",
    "macd": "MACD line/signal/histogram and its slope", "ma": "SMA/EMA/WMA: price vs average, average crosses, slope",
    "bollinger": "Bollinger Bands: band touches, %B, squeeze, squeeze releases, band walks", "keltner": "Keltner Channels",
    "donchian": "Donchian channel breakouts, its rising / falling midline with price above / below it, position in it", "psar": "Parabolic SAR",
    "ichimoku": "Ichimoku: price vs the cloud, TK crosses (by strength), kumo breakouts and twists, the lagging span, "
                "kijun bounces, the all-bullish signal; every length tunable",
    "obv": "On-balance volume vs its average", "cmf": "Chaikin Money Flow", "volume": "volume surges",
    "atr": "volatility regime (ATR % of price)", "supertrend": "Supertrend direction",
    "vwap": "VWAP (intraday) / typical price: crosses, pullback holds, reclaims, losses, stretch from it", "price_action": "dips from highs, bounces, gaps, streaks, inside days",
    "ttm": "TTM Squeeze: squeeze on, fired long / short, long / short trend, momentum turns and crosses",
    "heikin_ashi": "Heikin-Ashi candles: bullish / bearish runs, flips, strong candles without a wick",
    "rel_volume": "relative volume: this bar's volume against its average (spikes, droughts, rising)",
    "ribbon": "moving-average ribbon (short / medium / long, SMA / EMA / WMA, stacked or not) and average slopes",
    "pivots": "pivot points (classic / Fibonacci / Camarilla from the previous day, week or month): bounces off "
              "support, breakouts through resistance, rejections, breakdowns, position among the lines",
    "fibonacci": "Fibonacci retracements of the recent swing: pullbacks holding the 38.2 / 50 / 61.8% lines after a "
                 "rise, rallies failing at them after a fall, position on the scale",
    "compound": "compound setups, several indicators in one tunable rule: RSI pullback in an uptrend, squeeze "
                "breakout, Bollinger reversion, MACD turn below zero, Stochastic oversold cross, Donchian+ADX "
                "breakout, volume breakout, ATR dip in a trend, higher-low bounce, oscillator confluence, chandelier exit",
}
# typical move sizes per timeframe, for exit genes (target / trail %)
MOVE = {"1m": (0.1, 1.0), "5m": (0.15, 2.0), "10m": (0.2, 3.0), "30m": (0.3, 5.0), "1h": (0.5, 8.0), "1d": (2.0, 20.0)}


def R(ind, **p):
    return {"ind": ind, **p}


def C(left, op, right, tf=None):
    c = {"block": "compare", "left": left, "op": op, "right": right}
    return {**c, "tf": tf} if tf else c


def _rblock(b: str, rnd, **fixed) -> dict:
    """A named block (recipes.BLOCKS) at random settings within its ranges; `fixed` pins some of them."""
    c = {"block": b}
    for k, (lo, hi, df, typ) in recipes.BLOCKS[b][1].items():
        c[k] = fixed[k] if k in fixed else (rnd.randint(int(lo), int(hi)) if typ is int else round(rnd.uniform(lo, hi), 2))
    return c


def _ik(rnd) -> dict:
    """Ichimoku lengths: classic 9/26/52/26 half the time, else other lengths (shared by a whole condition)."""
    if rnd.random() < 0.5:
        return {}
    k = rnd.randint(20, 40)
    return dict(tenkan=rnd.randint(6, 20), kijun=k, senkou=rnd.randint(40, 90), displacement=k if rnd.random() < 0.6
                else rnd.randint(15, 40))


def _forge_blocks(prefix: str) -> list:
    return [b for b in recipes.FORGE if b.startswith(prefix)]


# the old Indicator Forge's conditions (recipes.FORGE) per family: (share of draws, generator)
def _forge_templates(fam: str, rnd: random.Random):
    u, ri, ch = rnd.uniform, rnd.randint, rnd.choice
    if fam == "ttm":
        if rnd.random() < 0.7:
            return _rblock(ch(_forge_blocks("ttm_")), rnd, bb_mult=2.0 if rnd.random() < 0.5 else round(u(1.5, 2.5), 2),
                           kc_mult=1.5 if rnd.random() < 0.5 else round(u(1, 2.2), 2))
        x = R("ttm_momentum", length=ri(10, 30))
        return ch([C(x, "crosses_above", 0), C(x, "crosses_below", 0), C(x, ">", round(u(0, 3), 2))])
    if fam == "heikin_ashi":
        if rnd.random() < 0.8:
            return _rblock(ch(_forge_blocks("ha_")), rnd, doji_pct=round(u(0, 0.3), 3),
                           wick_pct=round(u(0, 0.2), 3), bars=ri(1, 4))
        return C(R("ha_close"), "crosses_above", R("ha_open"))
    if fam == "rel_volume":
        x = R("rel_volume", period=ri(5, 50))
        return ch([C(x, ">", round(u(1.2, 4), 2)), C(x, "<", round(u(0.3, 0.8), 2)), C(x, "crosses_above", round(u(1.2, 3), 2)),
                   {"block": "trend", "ind": x, "dir": "rising", "bars": ri(2, 5)}])
    if fam == "ribbon":
        if rnd.random() < 0.7:
            s = ri(5, 40)
            m = ri(s + 5, 120)
            return _rblock(ch(_forge_blocks("ma_ribbon_")), rnd, short=s, medium=m, long=ri(m + 10, 250),
                           ma_type=ri(0, 2), stacked=ri(0, 1))
        x = R("ma_slope", ma_type=ri(0, 2), period=ri(10, 100), lag=ri(1, 10))
        return ch([C(x, ">", round(u(0, 1.5), 3)), C(x, "<", -round(u(0, 1.5), 3)), C(x, "crosses_above", 0)])
    if fam == "ichimoku" and rnd.random() < 0.5:
        m = _ik(rnd)
        if rnd.random() < 0.75:
            return _rblock(ch([b for b in recipes.ICHIMOKU if b in recipes.FORGE]), rnd, **m)
        L = lambda n: R(n, **m)
        return ch([C(L("ichimoku_kijun_dist"), ">", round(u(0.5, 10), 1)), C(L("ichimoku_kijun_dist"), "<", -round(u(0.5, 10), 1)),
                   C(L("ichimoku_cloud_dist"), ">", round(u(0, 15), 1)), C(L("ichimoku_cloud_pos"), "<", round(u(0.2, 0.8), 2)),
                   C(L("ichimoku_future_gap"), "crosses_above", 0), C(L("ichimoku_future_gap"), ">", round(u(0, 5), 2)),
                   {"block": "trend", "ind": L("ichimoku_kijun"), "dir": ch(["rising", "falling"]), "bars": ri(2, 10)},
                   {"block": "trend", "ind": L("ichimoku_tenkan"), "dir": "rising", "bars": ri(1, 5)}])
    if fam == "bollinger" and rnd.random() < 0.35:
        return _rblock(ch(_forge_blocks("bb_")), rnd, period=ri(10, 40))
    if fam == "vwap" and rnd.random() < 0.45:
        if rnd.random() < 0.6:
            return _rblock(ch(_forge_blocks("vwap_")), rnd, bars=ri(1, 12))
        x = R("vwap_dist")
        return ch([C(x, ">", round(u(0.3, 3), 2)), C(x, "<", -round(u(0.3, 3), 2))])
    if fam == "donchian" and rnd.random() < 0.45:
        if rnd.random() < 0.6:
            return _rblock(ch(_forge_blocks("donchian_")), rnd, period=ri(10, 60), bars=ri(2, 15))
        x = R("donchian_pos", period=ri(10, 60))
        return ch([C(x, "<", round(u(0.1, 0.5), 2)), C(x, ">", round(u(0.5, 0.95), 2)),
                   {"block": "trend", "ind": R("donchian_mid", period=ri(10, 60)), "dir": "rising", "bars": ri(2, 10)}])
    if fam == "macd" and rnd.random() < 0.3:
        x = R("macd_slope", fast=ri(5, 15), slow=ri(18, 40), signal=ri(5, 12), lag=ri(1, 5))
        return ch([C(x, "crosses_above", 0), C(x, ">", round(u(0, 0.3), 3)), C(x, "<", -round(u(0, 0.3), 3))])
    if fam == "ma" and rnd.random() < 0.2:
        x = R("ma_slope", ma_type=ri(0, 2), period=ri(5, 200), lag=ri(1, 10))
        return ch([C(x, ">", round(u(0, 1), 3)), C(x, "crosses_above", 0)])
    if fam == "pivots":
        pv = dict(period=ch([0, 1, 1, 1, 2]), style=ch([0, 0, 0, 1, 2]), session=ch([1, 1, 0]))
        if rnd.random() < 0.6:
            return _rblock(ch(_forge_blocks("pivot_")), rnd, **pv, level=ch([0, 1, 1, 2]),
                           touch_pct=round(u(0, 0.6), 2))
        L = lambda n: R(n, **pv)
        return ch([C(R("close"), "crosses_above", L(ch(["pivot_p", "pivot_r1"]))),
                   C(R("close"), ">", L("pivot_p")), C(R("close"), "<", L(ch(["pivot_s1", "pivot_s2"]))),
                   C(L("pivot_pos"), "<", -round(u(0.3, 1.5), 2)), C(L("pivot_pos"), ">", round(u(0.3, 1.5), 2)),
                   C(L("pivot_pos"), "crosses_above", round(u(-1, 0), 2))])
    if fam == "fibonacci":
        sw = dict(lookback=ri(20, 300), session=ch([0, 0, 1]))
        if rnd.random() < 0.6:
            return _rblock(ch(_forge_blocks("fib_")), rnd, **sw, level=ch([2, 3, 4, 4, 5]),
                           touch_pct=round(u(0, 0.8), 2), min_move_pct=round(u(2, 20), 1))
        d = ch([0, 1])
        return ch([C(R("fib_pos", **sw, direction=d), "<", round(u(0.2, 0.7), 2)),
                   C(R("fib_pos", **sw, direction=d), ">", round(u(0.3, 0.8), 2)),
                   C(R("close"), "crosses_above", R("fib_level", **sw, direction=d, level=ch([2, 3, 4]))),
                   C(R("fib_move", **sw), ">", 0)])
    if fam == "volume" and rnd.random() < 0.4:
        return C(R("rel_volume", period=ri(5, 50)), ">", round(u(1.2, 3.5), 2))
    return None


def _templates(fam: str, rnd: random.Random):
    """One random condition for an indicator family."""
    c = _forge_templates(fam, rnd)
    return c if c is not None else _templates_base(fam, rnd)


def _templates_base(fam: str, rnd: random.Random):
    u, ri, ch = rnd.uniform, rnd.randint, rnd.choice
    p = lambda lo, hi: ri(lo, hi)
    if fam == "rsi":
        n = p(2, 21)
        lag = p(1, 5)
        return ch([C(R("rsi", period=n), "<", round(u(8, 40))), C(R("rsi", period=n), ">", round(u(55, 85))),
                   C(R("rsi", period=n), "crosses_above", round(u(20, 45))),
                   C(R("rsi", period=n), "crosses_below", round(u(55, 80))),
                   # the RSI's derivative: turning up / down, and how hard (slope), speeding up (acceleration)
                   C(R("rsi_slope", period=n, lag=lag), "crosses_above", 0),
                   C(R("rsi_slope", period=n, lag=lag), ">", round(u(2, 15), 1)),
                   C(R("rsi_slope", period=n, lag=lag), "<", -round(u(2, 15), 1)),
                   C(R("rsi_accel", period=n, lag=lag), "crosses_above", 0)])
    if fam == "stochastic":
        n, sm = p(5, 21), p(1, 4)
        k, d = R("stoch_k", period=n, smooth=sm), R("stoch_d", period=n, smooth=sm)
        return ch([C(k, "<", round(u(5, 30))), C(k, "crosses_above", d), C(k, ">", round(u(70, 95)))])
    if fam == "stochrsi":
        x = R("stochrsi", period=p(7, 21))
        return ch([C(x, "<", round(u(3, 25))), C(x, "crosses_above", round(u(10, 30)))])
    if fam == "williams":
        x = R("williams_r", period=p(7, 21))
        return ch([C(x, "<", -round(u(75, 97))), C(x, "crosses_above", -80)])
    if fam == "cci":
        x = R("cci", period=p(10, 40))
        return ch([C(x, "<", -round(u(80, 220))), C(x, "crosses_above", -100), C(x, ">", round(u(80, 200)))])
    if fam == "mfi":
        x = R("mfi", period=p(7, 21))
        return ch([C(x, "<", round(u(10, 35))), C(x, ">", round(u(60, 85)))])
    if fam == "roc":
        x = R("roc", period=p(3, 40))
        return ch([C(x, ">", round(u(0, 8), 1)), C(x, "<", -round(u(1, 10), 1))])
    if fam == "adx":
        n = p(10, 21)
        return ch([C(R("adx", period=n), ">", round(u(18, 35))), C(R("adx", period=n), "<", round(u(15, 25))),
                   C(R("plus_di", period=n), ">", R("minus_di", period=n)),
                   C(R("plus_di", period=n), "crosses_above", R("minus_di", period=n))])
    if fam == "aroon":
        n = p(14, 40)
        return ch([C(R("aroon_up", period=n), ">", round(u(60, 95))), C(R("aroon_osc", period=n), "crosses_above", 0),
                   C(R("aroon_osc", period=n), ">", round(u(0, 60)))])
    if fam == "macd":
        f, sl, sg = p(5, 15), p(18, 40), p(5, 12)
        m = dict(fast=f, slow=sl, signal=sg)
        return ch([C(R("macd", **m), "crosses_above", R("macd_signal", **m)), C(R("macd_hist", **m), ">", 0),
                   C(R("macd_hist", **m), "crosses_above", 0), C(R("macd", **m), ">", 0)])
    if fam == "ma":
        kind = ch(["sma", "ema", "wma"]) if rnd.random() < 0.5 else "ema"
        a, b = sorted(rnd.sample(range(5, 201), 2))
        a = min(a, 100) if kind == "wma" else a
        b = min(b, 100) if kind == "wma" else b
        if a == b:
            b = a + 5
        return ch([C(R("close"), ">", R(kind, period=b)), C(R(kind, period=a), "crosses_above", R(kind, period=b)),
                   C(R("close"), "crosses_above", R(kind, period=a)),
                   {"block": "trend", "ind": R(kind, period=b), "dir": "rising", "bars": p(2, 10)},
                   C(R("close"), "<", R(kind, period=a, scale=round(u(0.9, 0.995), 3)))])
    if fam == "bollinger":
        m = dict(period=p(10, 40), mult=round(u(1.5, 3.0), 1))
        return ch([C(R("close"), "<", R("bb_lower", **m)), C(R("bb_pctb", **m), "<", round(u(-0.1, 0.2), 2)),
                   C(R("close"), "crosses_above", R("bb_lower", **m)), C(R("bb_width", **m), "<", round(u(0.02, 0.15), 3)),
                   C(R("close"), ">", R("bb_upper", **m))])
    if fam == "keltner":
        m = dict(period=p(10, 40), mult=round(u(1.0, 3.0), 1))
        return ch([C(R("close"), ">", R("kc_upper", **m)), C(R("close"), "<", R("kc_lower", **m)),
                   C(R("close"), "crosses_above", R("kc_lower", **m))])
    if fam == "donchian":
        n = p(10, 60)
        return ch([C(R("close"), ">", R("donchian_high", period=n)), C(R("close"), "<", R("donchian_low", period=n))])
    if fam == "psar":
        m = dict(step=round(u(0.01, 0.04), 3), max_step=round(u(0.1, 0.3), 2))
        return ch([C(R("close"), ">", R("psar", **m)), C(R("close"), "crosses_above", R("psar", **m))])
    if fam == "ichimoku":                                  # classic 9/26/52 half the time, else other lengths
        m = {} if rnd.random() < 0.5 else dict(tenkan=p(6, 20), kijun=p(20, 40), senkou=p(40, 90))
        if rnd.random() < 0.55:                            # one of the Ichimoku signals (recipes.ICHIMOKU)
            b = ch(recipes.ICHIMOKU)
            c = {"block": b, **m}
            if "strength" in recipes.BLOCKS[b][1]:
                c["strength"] = p(1, 3)
            if "need" in recipes.BLOCKS[b][1]:
                c["need"] = p(3, 4)
            if "touch_pct" in recipes.BLOCKS[b][1]:
                c["touch_pct"] = round(u(0, 2), 2)
            return c
        return ch([C(R("close"), ">", R("ichimoku_cloud_top", **m)), C(R("close"), "<", R("ichimoku_cloud_bottom", **m)),
                   C(R("ichimoku_tenkan", **m), "crosses_above", R("ichimoku_kijun", **m)),
                   C(R("close"), ">", R("ichimoku_kijun", **m)),
                   C(R("ichimoku_future_span_a", **m), ">", R("ichimoku_future_span_b", **m)),
                   C(R("ichimoku_chikou_gap", **m), ">", round(u(0, 10), 1)),
                   C(R("ichimoku_cloud_thickness", **m), ">", round(u(0.5, 8), 1))])
    if fam == "obv":
        return ch([C(R("obv"), ">", R("obv_ema", period=p(10, 50))),
                   {"block": "trend", "ind": R("obv"), "dir": "rising", "bars": p(2, 10)}])
    if fam == "cmf":
        x = R("cmf", period=p(10, 30))
        return ch([C(x, ">", round(u(0, 0.25), 2)), C(x, "<", -round(u(0.05, 0.25), 2))])
    if fam == "volume":
        return C(R("volume"), ">", R("volume_sma", period=p(10, 40), scale=round(u(1.2, 2.0), 2)))
    if fam == "atr":
        x = R("atr_pct", period=14)
        return ch([C(x, "<", round(u(0.2, 6), 2)), C(x, ">", round(u(0.2, 6), 2))])
    if fam == "supertrend":
        x = R("supertrend", period=p(7, 21), mult=round(u(1.5, 4), 1))
        return ch([C(x, ">", 0), C(x, "crosses_above", 0)])
    if fam == "vwap":
        return ch([C(R("close"), ">", R("vwap")), C(R("close"), "crosses_above", R("vwap")),
                   C(R("close"), "<", R("vwap", scale=round(u(0.98, 0.999), 3)))])
    if fam == "compound":                                  # a compound setup at random settings within its ranges
        b = ch(recipes.COMPOUND)
        c = {"block": b}
        for k, (lo, hi, df, typ) in recipes.BLOCKS[b][1].items():
            c[k] = ri(int(lo), int(hi)) if typ is int else round(u(lo, hi), 2)
        return c
    if fam == "price_action":
        return ch([{"block": "dip_from_high", "lookback": p(5, 40), "min_pct": round(u(2, 12), 1), "max_pct": 40},
                   {"block": "close_above_prior_high"}, {"block": "gap_down", "min_pct": round(u(0.5, 4), 1)},
                   {"block": "down_days", "days": p(2, 5)}, {"block": "inside_day"}])
    raise ValueError(f"unknown family {fam}")


TREND_FAMS = ("ma", "adx", "supertrend", "ichimoku", "macd", "aroon", "donchian", "psar")
SWING_FAMS = ("rsi", "bollinger", "stochastic", "stochrsi", "williams", "cci", "mfi", "vwap", "keltner", "roc",
              "price_action")
STYLES = {"free": "any mix the families allow",
          "uptrend_swing": "only while a long-term uptrend filter holds: buy the oversold dips, sell the overbought "
                           "spikes, again and again (trend filter + dip trigger + spike exit)",
          "multi_tf": "a council of 2-3 timeframes: each timeframe gets its own rules from any of the families (the "
                      "trading bars and coarser ones) and the strategy buys when the timeframes agree (all, or 2 of 3); "
                      "fam@tf pins which families each timeframe uses"}


def parse_plan(families: list, tf: str = "1d", filters: list | None = None) -> tuple:
    """fam@tf entries -> (families, trading tf, coarser tfs, plan [(fam, tf)]). The trading timeframe is the finest
    one named (a condition can only read its own or a coarser timeframe). No @: (families, tf, filters, None)."""
    if not any("@" in f for f in families):
        return families, tf, list(filters or []), None
    plan = []
    for f in families:
        fam, _, t = f.partition("@")
        t = t or tf
        if fam not in FAMILIES:
            raise ValueError(f"unknown indicator family {fam!r}; choose from {sorted(FAMILIES)}")
        if t not in recipes.TFS:
            raise ValueError(f"{f}: timeframe must be one of {recipes.TFS}")
        plan.append((fam, t))
    tfs = sorted({t for _, t in plan} | set(filters or []), key=recipes.TFS.index)
    if len({t for _, t in plan}) > recipes.MAX_TFS:
        raise ValueError(f"at most {recipes.MAX_TFS} timeframes work together in one strategy")
    base = tfs[0]
    return list(dict.fromkeys(fam for fam, _ in plan)), base, tfs[1:], plan


def uptrend(fam: str, rnd: random.Random):
    """A long-term 'is it an uptrend?' test from a trend family."""
    u, ri, ch = rnd.uniform, rnd.randint, rnd.choice
    if fam == "adx":
        n = ri(10, 21)
        return C(R("plus_di", period=n), ">", R("minus_di", period=n))      # direction, not just strength
    if fam == "supertrend":
        return C(R("supertrend", period=ri(7, 21), mult=round(u(2, 4), 1)), ">", 0)
    if fam == "ichimoku":
        return ch([C(R("close"), ">", R("ichimoku_span_b")), C(R("ichimoku_tenkan"), ">", R("ichimoku_kijun"))])
    if fam == "macd":
        return C(R("macd", fast=ri(8, 15), slow=ri(20, 40), signal=ri(6, 12)), ">", 0)
    if fam == "aroon":
        return C(R("aroon_osc", period=ri(14, 40)), ">", round(u(0, 50)))
    if fam == "donchian":
        return C(R("close"), ">", R("donchian_low", period=ri(20, 80), scale=round(u(1.02, 1.15), 2)))
    if fam == "psar":
        return C(R("close"), ">", R("psar", step=round(u(0.01, 0.03), 3), max_step=round(u(0.1, 0.25), 2)))
    kind = ch(["sma", "ema"])
    a, b = ri(10, 60), ri(80, 250)
    return ch([C(R("close"), ">", R(kind, period=b)), C(R(kind, period=a), ">", R(kind, period=b)),
               {"block": "trend", "ind": R(kind, period=b), "dir": "rising", "bars": ri(3, 15)}])


def swing(fam: str, side: str, rnd: random.Random):
    """An oversold (side='low', buy the dip) or overbought (side='high', sell the spike) extreme."""
    u, ri, ch = rnd.uniform, rnd.randint, rnd.choice
    lo = side == "low"
    if fam == "rsi":
        return C(R("rsi", period=ri(2, 14)), "<" if lo else ">", round(u(8, 35)) if lo else round(u(65, 92)))
    if fam == "bollinger":
        m = dict(period=ri(10, 30), mult=round(u(1.5, 3.0), 1))
        return ch([C(R("close"), "<", R("bb_lower", **m)), C(R("bb_pctb", **m), "<", round(u(-0.1, 0.15), 2))]) if lo \
            else ch([C(R("close"), ">", R("bb_upper", **m)), C(R("bb_pctb", **m), ">", round(u(0.85, 1.1), 2))])
    if fam == "stochastic":
        return C(R("stoch_k", period=ri(5, 21), smooth=ri(1, 4)), "<" if lo else ">",
                 round(u(5, 25)) if lo else round(u(75, 95)))
    if fam == "stochrsi":
        return C(R("stochrsi", period=ri(7, 21)), "<" if lo else ">", round(u(3, 20)) if lo else round(u(80, 97)))
    if fam == "williams":
        return C(R("williams_r", period=ri(7, 21)), "<" if lo else ">", -round(u(80, 97)) if lo else -round(u(3, 20)))
    if fam == "cci":
        return C(R("cci", period=ri(10, 40)), "<" if lo else ">", -round(u(90, 220)) if lo else round(u(90, 220)))
    if fam == "mfi":
        return C(R("mfi", period=ri(7, 21)), "<" if lo else ">", round(u(10, 30)) if lo else round(u(70, 90)))
    if fam == "vwap":
        return C(R("close"), "<" if lo else ">", R("vwap", scale=round(u(0.97, 0.997), 3) if lo else round(u(1.003, 1.03), 3)))
    if fam == "keltner":
        m = dict(period=ri(10, 30), mult=round(u(1.0, 2.5), 1))
        return C(R("close"), "<", R("kc_lower", **m)) if lo else C(R("close"), ">", R("kc_upper", **m))
    if fam == "roc":
        return C(R("roc", period=ri(2, 15)), "<" if lo else ">", -round(u(1, 8), 1) if lo else round(u(1, 8), 1))
    if lo:                                               # price_action
        return ch([{"block": "dip_from_high", "lookback": ri(5, 30), "min_pct": round(u(1, 8), 1), "max_pct": 30},
                   {"block": "down_days", "days": ri(2, 5)}, {"block": "gap_down", "min_pct": round(u(0.5, 3), 1)}])
    return {"block": "up_days", "days": ri(2, 5)}


class Seed:
    def __init__(self, families: list, tf: str = "1d", filters: list | None = None, style: str = "free"):
        families, tf, filters, plan = parse_plan(families, tf, filters)
        if plan:
            style = "multi_tf"
        self.plan = plan
        bad = [f for f in families if f not in FAMILIES]
        if bad or not families:
            raise ValueError(f"unknown indicator families {bad}; choose from {sorted(FAMILIES)}")
        if tf not in recipes.TFS:
            raise ValueError(f"tf must be one of {recipes.TFS}")
        if style not in STYLES:
            raise ValueError(f"style must be one of {sorted(STYLES)}")
        self.families = families
        self.tf = tf
        self.filters = [f for f in (filters or []) if recipes.TFS.index(f) > recipes.TFS.index(tf)]
        self.style = style
        self.trend_fams = [f for f in families if f in TREND_FAMS] or ["ma"]
        self.swing_fams = [f for f in families if f in SWING_FAMS] or ["rsi", "bollinger"]
        self.tfs = [tf] + self.filters
        if style == "multi_tf" and len(self.tfs) < 2:
            raise ValueError("multi_tf needs at least two timeframes: give coarser ones with --filter (e.g. --tf 5m "
                             "--filter 1h,1d) or pin pairs like rsi@5m,ma@1d")

    # multi_tf: a council of 2-3 timeframes. Each timeframe is a leg with its own rules (any block its families
    # allow: comparisons, trends, named setups, price action), and the strategy buys when the timeframes agree
    # (all of them, or with "agree": 2, any two of three).
    def leg_tfs(self) -> list:
        return sorted({t for _, t in self.plan}, key=recipes.TFS.index) if self.plan else list(self.tfs)

    def leg_fams(self, t: str) -> list:
        if self.plan:
            return [f for f, pt in self.plan if pt == t] or [f for f, _ in self.plan]
        return self.families

    def mtf_cond(self, rnd, tf: str | None = None):
        t = tf or rnd.choice(self.leg_tfs())
        c = _templates(rnd.choice(self.leg_fams(t)), rnd)
        c = {k: v for k, v in c.items() if k != "tf"}
        return {**c, "tf": t} if t != self.tf else c

    def leg(self, rnd, t: str) -> list:
        return [self.mtf_cond(rnd, t) for _ in range(rnd.choice((1, 1, 2, 2, 3)))]

    def mtf_entry(self, rnd) -> list:
        tfs = self.leg_tfs()
        k = len(tfs) if self.plan else rnd.choice([n for n in (2, 3) if n <= len(tfs)] or [len(tfs)])
        return [c for t in rnd.sample(tfs, k=min(k, recipes.MAX_TFS)) for c in self.leg(rnd, t)]

    def _legs(self, r: dict) -> dict:
        out = {}
        for c in r["entry"]:
            out.setdefault(recipes.cond_tf(c, self.tf), []).append(c)
        return out

    def repair(self, r: dict, rnd=None) -> dict:
        """multi_tf: 2..3 legs, each with 1..3 rules; exit signals only on the legs' timeframes; a valid vote."""
        if self.style != "multi_tf":
            return r
        rnd = rnd or random.Random()
        lg = self._legs(r)
        while len(lg) > recipes.MAX_TFS:
            lg.pop(rnd.choice(list(lg)))
        for t in lg:
            if len(lg[t]) > 3:
                lg[t] = rnd.sample(lg[t], 3)
        free = [t for t in self.leg_tfs() if t not in lg]
        for t in (list(free) if self.plan else []):                     # every pinned timeframe keeps its leg
            lg[t] = self.leg(rnd, t)
            free.remove(t)
        while len(lg) < 2 and free:
            t = free.pop(rnd.randrange(len(free)))
            lg[t] = self.leg(rnd, t)
        r["entry"] = [c for t in sorted(lg, key=lambda t: -recipes.TFS.index(t)) for c in lg[t]]
        ex = r.get("exit") or {}
        ex["exit_on"] = [c for c in ex.get("exit_on") or [] if recipes.cond_tf(c, self.tf) in lg]
        if ex.get("scale_out_on"):                     # the scale-out rules follow the same timeframes
            ex["scale_out_on"] = [c for c in ex["scale_out_on"] if recipes.cond_tf(c, self.tf) in lg]
            if not ex["scale_out_on"]:
                for k_ in ("scale_out_on", *recipes.SCALE_OUT):
                    ex.pop(k_, None)
        if not (ex.get("target_pct") or ex.get("trail_pct") or ex.get("time_stop_bars") or ex.get("stop_pct")
                or ex["exit_on"] or ex.get("flat_eod")):
            ex["time_stop_bars"] = rnd.randint(5, 40)
        if r.get("agree") and not (len(lg) == 3 and r["agree"] == 2):
            r.pop("agree")
        return r

    def mutate_mtf(self, r: dict, rnd) -> bool:
        """A structural change to the council (True), or False to fall through to the ordinary mutations."""
        lg = self._legs(r)
        op = rnd.random()
        free = [t for t in self.leg_tfs() if t not in lg]
        if op < 0.12 and free and len(lg) < recipes.MAX_TFS:            # a new timeframe joins
            t = rnd.choice(free)
            lg[t] = self.leg(rnd, t)
        elif op < 0.22 and len(lg) > 2 and not self.plan:                # a timeframe leaves (pinned ones stay)
            lg.pop(rnd.choice(list(lg)))
        elif op < 0.32 and free and not self.plan:                       # a whole leg moves to another timeframe
            old, t = rnd.choice(list(lg)), rnd.choice(free)
            lg[t] = [({**{k: v for k, v in c.items() if k != "tf"}, "tf": t} if t != self.tf
                      else {k: v for k, v in c.items() if k != "tf"}) for c in lg.pop(old)
                     if c["block"] != "any"] or self.leg(rnd, t)
        elif op < 0.45:                                                  # a leg gains a rule
            t = rnd.choice(list(lg))
            lg[t].append(self.mtf_cond(rnd, t))
        elif op < 0.55:                                                  # a leg loses a rule
            t = rnd.choice([t for t in lg if len(lg[t]) > 1] or [None])
            if t is None:
                return False
            lg[t].pop(rnd.randrange(len(lg[t])))
        elif op < 0.62 and len(lg) == 3:                                 # all agree <-> 2 of 3
            if r.get("agree"):
                r.pop("agree")
            else:
                r["agree"] = 2
            return True
        else:
            return False
        r["entry"] = [c for cs in lg.values() for c in cs]
        return True

    # roles (uptrend_swing): entry[0] = the trend filter, entry[1:] = dip triggers, exit_on = spike exits
    def filter(self, rnd):
        c = uptrend(rnd.choice(self.trend_fams), rnd)
        return {**c, "tf": rnd.choice(self.filters)} if self.filters else c

    def dip(self, rnd):
        return swing(rnd.choice(self.swing_fams), "low", rnd)

    def spike(self, rnd):
        return swing(rnd.choice(self.swing_fams), "high", rnd)

    def plain(self, rnd):
        c = _templates(rnd.choice(self.families), rnd)
        if self.filters and c["block"] in ("compare", "trend") and rnd.random() < 0.35:
            c = {**c, "tf": rnd.choice(self.filters)}
        return c

    def cond(self, rnd):
        if self.style == "multi_tf":
            return self.mtf_cond(rnd)
        return logic(self.plain(rnd), rnd, lambda: self.plain(rnd))

    def exit(self, rnd) -> dict:
        lo, hi = MOVE[self.tf]
        e = {"target_pct": round(rnd.uniform(lo, hi), 2) if rnd.random() < 0.8 else 0,
             "trail_pct": round(rnd.uniform(lo * 0.6, hi * 0.6), 2) if rnd.random() < 0.5 else 0,
             "time_stop_bars": rnd.randint(3, 60) if rnd.random() < 0.7 else 0,
             "stop_pct": round(rnd.uniform(lo, hi), 2) if rnd.random() < 0.3 else 0,
             "flat_eod": self.tf != "1d" and rnd.random() < 0.4, "exit_on": []}
        e["trail_after_pct"] = round(rnd.uniform(0, hi * 0.5), 2) if e["trail_pct"] else 0
        if rnd.random() < 0.3:
            e["exit_on"] = [self.cond(rnd)]
            if self.style != "uptrend_swing" and rnd.random() < 0.35:    # a gated sell: precondition, then trigger
                e["exit_on"] = [{"block": "armed", "arm": [self.cond(rnd)], "then": e["exit_on"]}]
        if rnd.random() < 0.15:
            e["min_hold_bars"] = rnd.randint(2, 20)
        if rnd.random() < 0.15:
            e["cooldown_bars"] = rnd.randint(2, 30)
        if rnd.random() < 0.15:                                       # scale in on fresh signals
            e["max_layers"] = rnd.randint(2, 4)
            if rnd.random() < 0.5:
                e["add_below_pct"] = round(rnd.uniform(0.3, 3) * MOVE[self.tf][0] / 0.3, 2)
        if not (e["target_pct"] or e["trail_pct"] or e["time_stop_bars"] or e["exit_on"] or e["flat_eod"]):
            e["time_stop_bars"] = rnd.randint(5, 40)
        return e

    def random(self, rnd) -> dict:
        if self.style == "uptrend_swing":
            e = self.exit(rnd)
            e["exit_on"] = [self.spike(rnd)]
            if rnd.random() < 0.5:
                e["target_pct"] = 0                       # let the spike exit do the selling
            return {"tf": self.tf, "entry": [self.filter(rnd)] + [self.dip(rnd) for _ in range(rnd.randint(1, 2))],
                    "exit": e}
        if self.style == "multi_tf":
            r = {"tf": self.tf, "entry": self.mtf_entry(rnd), "exit": self.exit(rnd)}
            if len(self._legs(r)) == 3 and rnd.random() < 0.3:
                r["agree"] = 2
            return self.repair(r, rnd)
        return {"tf": self.tf, "entry": [self.cond(rnd) for _ in range(rnd.randint(1, 3))], "exit": self.exit(rnd)}


def _jitter(x, rnd):
    if isinstance(x, bool):
        return x
    if isinstance(x, int):
        return max(0, x + rnd.choice([-1, 1]) * max(1, round(abs(x) * 0.2)))   # recipes.validate clamps to the range
    if isinstance(x, float):
        return round(x * rnd.uniform(0.8, 1.2) if x else rnd.uniform(-0.05, 0.05), 4)
    return x


LOGIC_P = 0.3                     # share of new conditions the breeder wraps in logic (finer patterns)


def logic(c: dict, rnd, more) -> dict:
    """Sometimes wrap a condition in logic, so the breeder can find patterns that a single reading cannot express:
    within N bars (it happened recently: an event, then the trigger later), held for N bars (it has lasted), not (it
    must not hold: a veto, the old forge's block side), any of two (either reading will do). more() draws another."""
    if rnd.random() >= LOGIC_P or c.get("block") in ("any", "all", "not", "within", "held_for"):
        return c
    k = rnd.random()
    if k < 0.4:
        return {"block": "within", "bars": rnd.randint(2, 12), "of": c}
    if k < 0.6:
        return {"block": "held_for", "bars": rnd.randint(2, 6), "of": c}
    if k < 0.8:
        return {"block": "not", "of": c}
    return {"block": "any", "of": [c, more()]}


def _leaves(c: dict) -> list:
    """Every condition inside c (c itself first, then nested ones): the places a number can be nudged."""
    out = [c]
    for k in ("of", "arm", "then"):
        v = c.get(k)
        for x in (v if isinstance(v, list) else [v] if isinstance(v, dict) else []):
            out += _leaves(x)
    return out


def _nudge(c: dict, rnd):
    """Change one number in condition c (or a condition nested in it). In a comparison of two lines that share a
    setting (e.g. both Ichimoku spans' lengths), the setting moves on both sides together."""
    leaf = rnd.choice(_leaves(c))
    if leaf["block"] == "compare":
        if isinstance(leaf["right"], (int, float)) and not isinstance(leaf["right"], bool) and rnd.random() < 0.6:
            leaf["right"] = round(leaf["right"] * rnd.uniform(0.85, 1.15) + rnd.uniform(-1, 1), 3)
            return
        refs = [leaf["left"]] + ([leaf["right"]] if isinstance(leaf["right"], dict) else [])
        ref = rnd.choice(refs)
        ks = [k for k in ref if k not in ("ind",)]
        if ks:
            k = rnd.choice(ks)
            old, new = ref[k], _jitter(ref[k], rnd)
            for r_ in refs:
                if r_ is ref or (k in r_ and r_[k] == old and k != "scale"):
                    r_[k] = new
        return
    if leaf["block"] == "trend":
        ks = [k for k in leaf["ind"] if k != "ind"] + ["bars"]
        k = rnd.choice(ks)
        tgt = leaf if k == "bars" else leaf["ind"]
        tgt[k] = _jitter(tgt[k], rnd)
        return
    ks = [k for k, v in leaf.items() if k not in ("block", "dir", "ind", "tf") and isinstance(v, (int, float))]
    if ks:
        k = rnd.choice(ks)
        leaf[k] = _jitter(leaf[k], rnd)


def mutate(r: dict, seed: Seed, rnd) -> dict:
    r = json.loads(json.dumps(r))
    ent = r["entry"]
    if seed.style == "multi_tf" and rnd.random() < 0.45 and seed.mutate_mtf(r, rnd):
        return seed.repair(r, rnd)
    op = rnd.random()
    if op < 0.35:                                         # nudge a number (nested ones too)
        _nudge(rnd.choice(ent), rnd)
        if r["exit"].get("exit_on") and rnd.random() < 0.25:
            _nudge(rnd.choice(r["exit"]["exit_on"]), rnd)
    elif op < 0.55:                                       # swap a condition (within its role)
        i = rnd.randrange(len(ent))
        if seed.style == "uptrend_swing":
            ent[i] = seed.filter(rnd) if i == 0 else seed.dip(rnd)
        elif seed.style == "multi_tf":                     # a new rule on the same timeframe
            ent[i] = seed.mtf_cond(rnd, recipes.cond_tf(ent[i], seed.tf))
        else:
            ent[i] = seed.cond(rnd)
    elif op < 0.65 and len(ent) < 4 and seed.style != "multi_tf":
        ent.append(seed.dip(rnd) if seed.style == "uptrend_swing" else seed.cond(rnd))
    elif op < 0.72 and len(ent) > (2 if seed.style == "uptrend_swing" else 1):
        ent.pop(rnd.randrange(1 if seed.style == "uptrend_swing" else 0, len(ent)))
    elif op < 0.8 and seed.style == "uptrend_swing":     # a new spike exit
        r["exit"]["exit_on"] = [seed.spike(rnd)]
    else:                                                 # exits
        e, fresh = r["exit"], seed.exit(rnd)
        k = rnd.choice(["target_pct", "trail_pct", "time_stop_bars", "stop_pct", "flat_eod", "exit_on",
                        "min_hold_bars", "cooldown_bars", "max_layers"])
        if k in ("target_pct", "trail_pct", "time_stop_bars", "stop_pct") and e.get(k) and rnd.random() < 0.6:
            e[k] = _jitter(e[k], rnd)
        elif not (k == "exit_on" and seed.style == "uptrend_swing"):
            e[k] = fresh.get(k, 0)
            if k == "trail_pct":
                e["trail_after_pct"] = fresh["trail_after_pct"]
    return seed.repair(r, rnd)


def crossover(a: dict, b: dict, rnd, seed: "Seed | None" = None) -> dict:
    if seed is not None and seed.style == "uptrend_swing":
        head = (a if rnd.random() < 0.5 else b)["entry"][:1]
        pool = a["entry"][1:] + b["entry"][1:]
        ent = head + rnd.sample(pool, k=min(len(pool), rnd.randint(1, 2)))
        ex = {k: (a["exit"] if rnd.random() < 0.5 else b["exit"]).get(k) for k in set(a["exit"]) | set(b["exit"])}
        return {"tf": a["tf"], "entry": json.loads(json.dumps(ent)), "exit": json.loads(json.dumps(ex))}
    if seed is not None and seed.style == "multi_tf":    # each timeframe's leg comes whole from one parent
        la, lb = seed._legs(a), seed._legs(b)
        lg = {t: (la if t in la and (t not in lb or rnd.random() < 0.5) else lb)[t] for t in set(la) | set(lb)}
        keep = sorted(lg) if seed.plan else rnd.sample(sorted(lg), k=min(len(lg), rnd.choice((2, 3))))
        ex = {k: (a["exit"] if rnd.random() < 0.5 else b["exit"]).get(k) for k in set(a["exit"]) | set(b["exit"])}
        child = {"tf": a["tf"], "entry": json.loads(json.dumps([c for t in keep for c in lg[t]])),
                 "exit": json.loads(json.dumps(ex))}
        if (a if rnd.random() < 0.5 else b).get("agree"):
            child["agree"] = 2
        return seed.repair(child, rnd)
    pool = a["entry"] + b["entry"]
    ent = rnd.sample(pool, k=min(len(pool), rnd.randint(1, 4)))
    ex = {k: (a["exit"] if rnd.random() < 0.5 else b["exit"]).get(k) for k in set(a["exit"]) | set(b["exit"])}
    child = {"tf": a["tf"], "entry": json.loads(json.dumps(ent)), "exit": json.loads(json.dumps(ex))}
    return seed.repair(child) if seed is not None else child


def sessions_for(data: dict, seed: "Seed") -> list:
    """Which sessions to breed in: regular always; also 24h (indicators on around-the-clock bars) when the setting is
    on, the strategy reads an intraday timeframe, and around-the-clock bars exist for it."""
    from dreadfox import bars
    tfs = [seed.tf] + list(seed.filters or [])
    if bars.ext_on() and any(t != "1d" and f"24h:{t}" in data for t in tfs):
        return ["regular", "24h"]
    return ["regular"]


def evolve(data: dict, seed: "Seed", rnd=None, budget_s: float = 90, **kw) -> dict:
    """Breed the best recipe for one ticker in every session that applies (sessions_for) and keep the better winner,
    compared on the same calendar window (the around-the-clock archive reaches further back). The result lists
    both: "sessions": {session: {rules, score, oos, trades, oos_trades, from}}."""
    sess = sessions_for(data, seed)
    if len(sess) == 1:
        return evolve_one(data, seed, rnd, budget_s=budget_s, **kw)
    st = kw.get("st") or backtest.settings()
    outs = {}
    for s_ in sess:
        try:
            outs[s_] = evolve_one(data, seed, rnd, budget_s=budget_s / len(sess), session=s_, **kw)
        except ValueError as e:
            outs[s_] = {"error": str(e)}
    ok = {s_: o for s_, o in outs.items() if o.get("recipe") and o.get("result")}
    if not ok:
        raise ValueError("; ".join(f"{s_}: {o.get('error', 'no winner')}" for s_, o in outs.items()))
    since = max(str(o["result"]["full"]["from"]) for o in ok.values())
    fair = {}
    for s_, o in ok.items():                              # judge both on the same calendar window
        res = backtest.evaluate(o["recipe"], data, st, since=since, min_bars=3) or o["result"]
        fair[s_] = (res["out_of_sample"]["score"], res["full"]["score"])
    win = max(ok, key=lambda s_: fair[s_])
    out = dict(ok[win])
    out["session"] = win
    out["sessions"] = {s_: ({"rules": recipes.describe(o["recipe"]), "score": o["result"]["full"]["score"],
                             "oos": o["result"]["out_of_sample"]["score"], "trades": o["result"]["full"]["trades"],
                             "oos_trades": o["result"]["out_of_sample"]["trades"], "from": o["result"]["full"]["from"],
                             "same_window": {"since": since, "score": fair[s_][1], "oos": fair[s_][0]}}
                            if s_ in ok else {"error": o.get("error", "no winner")}) for s_, o in outs.items()}
    out["evaluated"] = sum(o.get("evaluated", 0) for o in ok.values())
    out["seconds"] = round(sum(o.get("seconds", 0) for o in ok.values()), 1)
    return out


def evolve_one(data: dict, seed: "Seed", rnd=None, pop: int = 40, max_gens: int = 60, patience: int = 8,
               budget_s: float = 90, min_trades: int = 5, ancestors: list | None = None, st: dict | None = None,
               session: str = "regular") -> dict:
    """Breed the best recipe for one ticker in one session. data: {tf: bars} (data_for). Returns the winner and
    the evolution log."""
    rnd = rnd or random.Random()
    st = st or backtest.settings()
    full_data = data
    data = backtest.view(data, session)
    if seed.tf not in data:
        raise ValueError(f"no {seed.tf} bars in the archive for this ticker")
    ms = backtest.series_for(full_data, session, seed.tf, "regular")   # bred trading regular hours; each finalist is
    ms_ext = (backtest.series_for(full_data, session, seed.tf, st["trade_hours"])   # also tried outside them
              if st.get("trade_hours", "regular") != "regular" and seed.tf != "1d" else None)
    n = len(ms.b.bars)
    lo = backtest.warmup(ms)
    if n - lo < 80:
        raise ValueError(f"only {n} {seed.tf} bars: too little history to evolve on")
    split = lo + int((n - lo) * (1 - backtest.OOS_FRACTION))
    kw = dict(oath=st["oath"], min_lock_pct=st["min_lock_pct"], cost_bps=st["cost_bps"], series=ms,
              ext_cost_bps=st.get("ext_cost_bps", 0.0))
    cache = {}

    def fit(r):
        try:
            r = recipes.validate({**r, "session": session})
        except (ValueError, TypeError):
            return None, -1e9
        key = recipes.gid(r)
        if key not in cache:
            m = backtest.run(r, None, start=lo, end=split, **kw)
            f = backtest.score(m) - 4.0 * max(0, min_trades - m["trades"])
            cache[key] = (r, f, m["trades"])
        return cache[key][0], cache[key][1]

    population = []
    for a in ancestors or []:                             # last nights' best for this ticker/timeframe
        if a.get("tf", "1d") == seed.tf and (a.get("session") == "24h") == (session == "24h"):
            population.append(a)
    while len(population) < pop:
        population.append(seed.random(rnd))
    t0, best_f, stale, log = time.time(), -1e9, 0, []
    gen = 0
    for gen in range(1, max_gens + 1):
        scored = sorted(((fit(r)) for r in population), key=lambda x: -x[1])
        scored = [x for x in scored if x[0] is not None]
        top = scored[0][1] if scored else -1e9
        log.append(round(top, 2))
        if top > best_f + 0.01:
            best_f, stale = top, 0
        else:
            stale += 1
        if stale >= patience or time.time() - t0 > budget_s:
            break
        elite = [r for r, _ in scored[:4]]

        def pick():
            cand = rnd.sample(scored, k=min(3, len(scored)))
            return max(cand, key=lambda x: x[1])[0]
        nxt = list(elite)
        while len(nxt) < pop:
            child = crossover(pick(), pick(), rnd, seed) if rnd.random() < 0.5 else pick()
            nxt.append(mutate(child, seed, rnd))
        population = nxt
    finals = sorted(cache.values(), key=lambda x: -x[1])[:8]
    best, best_key = None, None
    hours_info = None
    for r, f, trades in finals:
        if trades < min_trades:
            continue
        res = backtest.evaluate(r, data, st, series=ms)
        if ms_ext is not None:                            # the same rules trading outside regular hours too
            r, res, hi = backtest.try_hours(r, full_data, st, res=res, series=ms, ext_series=ms_ext)
        else:
            hi = None
        if not res:
            continue
        key = (res["out_of_sample"]["score"], res["full"]["score"])
        if best_key is None or key > best_key:
            best, best_key, hours_info = (r, res), key, hi
    if best is None and finals:                           # nothing traded enough: take the fittest anyway
        r = finals[0][0]
        best = (r, backtest.evaluate(r, data, st, series=ms))
    return {"recipe": best[0] if best else None, "result": best[1] if best else None,
            "generations": gen, "evaluated": len(cache), "fitness_by_generation": log,
            "seconds": round(time.time() - t0, 1), "families": seed.families, "tf": seed.tf,
            "filters": seed.filters, "style": seed.style, "hours": hours_info,
            "top": [{"rules": recipes.describe(r), "fitness": round(f, 2), "trades": t} for r, f, t in finals[:5]]}


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    sym, fams = argv[0].upper(), argv[1].split(",")
    tf = argv[argv.index("--tf") + 1] if "--tf" in argv else "1d"
    flt = argv[argv.index("--filter") + 1].split(",") if "--filter" in argv else []
    style = argv[argv.index("--style") + 1] if "--style" in argv else "free"
    out = evolve(backtest.data_for(sym), Seed(fams, tf, flt, style))
    r, res = out["recipe"], out["result"]
    print(f"{sym} {out['generations']} generations, {out['evaluated']} strategies, {out['seconds']}s; "
          f"best fitness by generation {out['fitness_by_generation']}")
    if r:
        print(recipes.describe(r))
        print(json.dumps({k: res[k]["score"] for k in res}), res["full"]["trades"], "trades")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


# ---------------- tuning Fox Classic for one ticker ----------------

CLASSIC_RANGES = {"dip_pct": (2, 15, float), "bo_lookback": (10, 60, int), "bo_volume_mult": (1.0, 3.0, float),
                  "pb_touch_pct": (0, 3, float), "rv_selloff60": (-40, -5, float), "rv_selloff20": (-25, -3, float),
                  "rv_oversold": (20, 45, float), "rv_look": (5, 20, int), "rv_turn": (2, 12, float),
                  "act_atr": (0.5, 3, float), "k_strong": (1.5, 6, float), "k_up": (1, 5, float),
                  "k_weak": (0.5, 3, float), "k_down": (0.3, 2, float), "time_stop_days": (5, 40, int)}
SETUPS = ["dip", "breakout", "pullback", "reversal"]


def _clamp(k, v):
    lo, hi, typ = CLASSIC_RANGES[k]
    v = max(lo, min(hi, v))
    return int(round(v)) if typ is int else round(v, 3)


def tune_classic(data: dict, rnd=None, pop: int = 30, max_gens: int = 40, patience: int = 8, budget_s: float = 120,
                 min_trades: int = 5, st: dict | None = None) -> dict:
    """Breed the best settings of the Fox's own rules (Fox Classic) for one ticker, same selection as evolve()."""
    rnd = rnd or random.Random()
    st = st or backtest.settings()
    if "1d" not in data:
        raise ValueError("Fox Classic trades daily bars; none in the archive")
    ms = recipes.Multi(data, "1d")
    n = len(ms.b.bars)
    lo = backtest.WARMUP
    if n - lo < 80:
        raise ValueError("too little daily history to tune on")
    split = lo + int((n - lo) * (1 - backtest.OOS_FRACTION))
    kw = dict(oath=st["oath"], min_lock_pct=st["min_lock_pct"], cost_bps=st["cost_bps"], series=ms)
    base = backtest.fox_classic()["classic"]
    cache = {}

    def key(p):
        return json.dumps(p, sort_keys=True)

    def fit(p):
        k = key(p)
        if k not in cache:
            r = backtest.fox_classic(**p)
            m = backtest.run(r, None, start=lo, end=split, **kw)
            cache[k] = (p, r, backtest.score(m) - 4.0 * max(0, min_trades - m["trades"]), m["trades"])
        return cache[k][2]

    def rand_p():
        p = {k: _clamp(k, base[k] * rnd.uniform(0.6, 1.6) if base[k] else rnd.uniform(*CLASSIC_RANGES[k][:2]))
             for k in CLASSIC_RANGES}
        p["setups"] = [s for s in SETUPS if rnd.random() < 0.75] or [rnd.choice(SETUPS)]
        return p

    def mutate_p(p):
        p = json.loads(json.dumps(p))
        if rnd.random() < 0.2:
            s = rnd.choice(SETUPS)
            p["setups"] = sorted(set(p["setups"]) ^ {s}, key=SETUPS.index) or [s]
        for _ in range(rnd.randint(1, 3)):
            k = rnd.choice(list(CLASSIC_RANGES))
            p[k] = _clamp(k, p[k] * rnd.uniform(0.8, 1.25) + rnd.uniform(-0.5, 0.5))
        return p

    def cross(a, b):
        c = {k: (a if rnd.random() < 0.5 else b)[k] for k in CLASSIC_RANGES}
        c["setups"] = (a if rnd.random() < 0.5 else b)["setups"]
        return c

    population = [{**{k: base[k] for k in CLASSIC_RANGES}, "setups": list(SETUPS)}]   # the config values compete too
    while len(population) < pop:
        population.append(rand_p())
    t0, best_f, stale, log, gen = time.time(), -1e9, 0, [], 0
    for gen in range(1, max_gens + 1):
        scored = sorted(((p, fit(p)) for p in population), key=lambda x: -x[1])
        log.append(round(scored[0][1], 2))
        if scored[0][1] > best_f + 0.01:
            best_f, stale = scored[0][1], 0
        else:
            stale += 1
        if stale >= patience or time.time() - t0 > budget_s:
            break
        elite = [p for p, _ in scored[:4]]

        def pick():
            return max(rnd.sample(scored, k=min(3, len(scored))), key=lambda x: x[1])[0]
        nxt = list(elite)
        while len(nxt) < pop:
            nxt.append(mutate_p(cross(pick(), pick()) if rnd.random() < 0.5 else pick()))
        population = nxt
    finals = sorted(cache.values(), key=lambda x: -x[2])[:8]
    base_entry = cache.get(key({**{k: base[k] for k in CLASSIC_RANGES}, "setups": list(SETUPS)}))
    if base_entry and base_entry not in finals:
        finals.append(base_entry)                          # your settings always stay in the final selection
    best, best_key = None, None
    for p, r, f, trades in finals:
        if trades < min_trades:
            continue
        res = backtest.evaluate(r, data, st, series=ms)
        if res and (best_key is None or (res["out_of_sample"]["score"], res["full"]["score"]) > best_key):
            best, best_key = (p, r, res), (res["out_of_sample"]["score"], res["full"]["score"])
    if best is None and finals:
        p, r = finals[0][0], finals[0][1]
        best = (p, r, backtest.evaluate(r, data, st, series=ms))
    return {"recipe": best[1] if best else None, "result": best[2] if best else None, "params": best[0] if best else None,
            "generations": gen, "evaluated": len(cache), "fitness_by_generation": log,
            "seconds": round(time.time() - t0, 1), "families": ["fox_classic"], "tf": "1d", "filters": [],
            "style": "fox_classic",
            "top": [{"rules": recipes.describe(r), "fitness": round(f, 2), "trades": t} for _, r, f, t in finals[:5]]}
