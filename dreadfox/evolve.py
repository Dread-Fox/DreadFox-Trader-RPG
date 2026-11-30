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
spikes, repeated while the trend holds; mutations keep each condition in its role).
"""
import json
import random
import sys
import time

from dreadfox import backtest, recipes, ta

FAMILIES = {
    "rsi": "RSI oversold/overbought and level crosses", "stochastic": "Stochastic %K/%D",
    "stochrsi": "Stochastic RSI", "williams": "Williams %R", "cci": "Commodity Channel Index",
    "mfi": "Money Flow Index (volume-weighted RSI)", "roc": "Rate of change / momentum",
    "adx": "ADX trend strength and +DI/-DI", "aroon": "Aroon up/down/oscillator",
    "macd": "MACD line/signal/histogram", "ma": "SMA/EMA/WMA: price vs average, average crosses, slope",
    "bollinger": "Bollinger Bands: band touches, %B, squeeze", "keltner": "Keltner Channels",
    "donchian": "Donchian channel breakouts", "psar": "Parabolic SAR", "ichimoku": "Ichimoku cloud and lines",
    "obv": "On-balance volume vs its average", "cmf": "Chaikin Money Flow", "volume": "volume surges",
    "atr": "volatility regime (ATR % of price)", "supertrend": "Supertrend direction",
    "vwap": "VWAP (intraday) / typical price", "price_action": "dips from highs, bounces, gaps, streaks, inside days",
}
# typical move sizes per timeframe, for exit genes (target / trail %)
MOVE = {"1m": (0.1, 1.0), "5m": (0.15, 2.0), "10m": (0.2, 3.0), "30m": (0.3, 5.0), "1h": (0.5, 8.0), "1d": (2.0, 20.0)}


def R(ind, **p):
    return {"ind": ind, **p}


def C(left, op, right, tf=None):
    c = {"block": "compare", "left": left, "op": op, "right": right}
    return {**c, "tf": tf} if tf else c


def _templates(fam: str, rnd: random.Random):
    """One random condition for an indicator family."""
    u, ri, ch = rnd.uniform, rnd.randint, rnd.choice
    p = lambda lo, hi: ri(lo, hi)
    if fam == "rsi":
        n = p(2, 21)
        return ch([C(R("rsi", period=n), "<", round(u(8, 40))), C(R("rsi", period=n), ">", round(u(55, 85))),
                   C(R("rsi", period=n), "crosses_above", round(u(20, 45))),
                   C(R("rsi", period=n), "crosses_below", round(u(55, 80)))])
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
    if fam == "ichimoku":
        return ch([C(R("close"), ">", R("ichimoku_span_b")), C(R("close"), ">", R("ichimoku_span_a")),
                   C(R("ichimoku_tenkan"), "crosses_above", R("ichimoku_kijun")), C(R("close"), ">", R("ichimoku_kijun"))])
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
                           "spikes, again and again (trend filter + dip trigger + spike exit)"}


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

    # roles (uptrend_swing): entry[0] = the trend filter, entry[1:] = dip triggers, exit_on = spike exits
    def filter(self, rnd):
        c = uptrend(rnd.choice(self.trend_fams), rnd)
        return {**c, "tf": rnd.choice(self.filters)} if self.filters else c

    def dip(self, rnd):
        return swing(rnd.choice(self.swing_fams), "low", rnd)

    def spike(self, rnd):
        return swing(rnd.choice(self.swing_fams), "high", rnd)

    def cond(self, rnd):
        c = _templates(rnd.choice(self.families), rnd)
        if self.filters and c["block"] in ("compare", "trend") and rnd.random() < 0.35:
            c = {**c, "tf": rnd.choice(self.filters)}
        return c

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
        return {"tf": self.tf, "entry": [self.cond(rnd) for _ in range(rnd.randint(1, 3))], "exit": self.exit(rnd)}


def _jitter(x, rnd):
    if isinstance(x, bool):
        return x
    if isinstance(x, int):
        return max(1, x + rnd.choice([-1, 1]) * max(1, round(abs(x) * 0.2)))
    if isinstance(x, float):
        return round(x * rnd.uniform(0.8, 1.2) if x else rnd.uniform(-0.05, 0.05), 4)
    return x


def mutate(r: dict, seed: Seed, rnd) -> dict:
    r = json.loads(json.dumps(r))
    op = rnd.random()
    ent = r["entry"]
    if op < 0.35:                                         # nudge a number
        c = rnd.choice(ent)
        if c["block"] == "compare":
            if isinstance(c["right"], (int, float)) and not isinstance(c["right"], bool):
                c["right"] = round(c["right"] * rnd.uniform(0.85, 1.15) + rnd.uniform(-1, 1), 3)
            else:
                ref = rnd.choice([c["left"], c["right"]] if isinstance(c["right"], dict) else [c["left"]])
                ks = [k for k in ref if k not in ("ind",)]
                if ks:
                    k = rnd.choice(ks)
                    ref[k] = _jitter(ref[k], rnd)
        else:
            ks = [k for k in c if k not in ("block", "dir", "ind", "tf")]
            if ks:
                k = rnd.choice(ks)
                c[k] = _jitter(c[k], rnd)
    elif op < 0.55:                                       # swap a condition (within its role)
        i = rnd.randrange(len(ent))
        if seed.style == "uptrend_swing":
            ent[i] = seed.filter(rnd) if i == 0 else seed.dip(rnd)
        else:
            ent[i] = seed.cond(rnd)
    elif op < 0.65 and len(ent) < 4:
        ent.append(seed.dip(rnd) if seed.style == "uptrend_swing" else seed.cond(rnd))
    elif op < 0.72 and len(ent) > (2 if seed.style == "uptrend_swing" else 1):
        ent.pop(rnd.randrange(1 if seed.style == "uptrend_swing" else 0, len(ent)))
    elif op < 0.8 and seed.style == "uptrend_swing":     # a new spike exit
        r["exit"]["exit_on"] = [seed.spike(rnd)]
    else:                                                 # exits
        e, fresh = r["exit"], seed.exit(rnd)
        k = rnd.choice(["target_pct", "trail_pct", "time_stop_bars", "stop_pct", "flat_eod", "exit_on"])
        if k in ("target_pct", "trail_pct", "time_stop_bars", "stop_pct") and e.get(k) and rnd.random() < 0.6:
            e[k] = _jitter(e[k], rnd)
        elif not (k == "exit_on" and seed.style == "uptrend_swing"):
            e[k] = fresh[k]
            if k == "trail_pct":
                e["trail_after_pct"] = fresh["trail_after_pct"]
    return r


def crossover(a: dict, b: dict, rnd, seed: "Seed | None" = None) -> dict:
    if seed is not None and seed.style == "uptrend_swing":
        head = (a if rnd.random() < 0.5 else b)["entry"][:1]
        pool = a["entry"][1:] + b["entry"][1:]
        ent = head + rnd.sample(pool, k=min(len(pool), rnd.randint(1, 2)))
        ex = {k: (a["exit"] if rnd.random() < 0.5 else b["exit"]).get(k) for k in set(a["exit"]) | set(b["exit"])}
        return {"tf": a["tf"], "entry": json.loads(json.dumps(ent)), "exit": json.loads(json.dumps(ex))}
    pool = a["entry"] + b["entry"]
    ent = rnd.sample(pool, k=min(len(pool), rnd.randint(1, 4)))
    ex = {k: (a["exit"] if rnd.random() < 0.5 else b["exit"]).get(k) for k in set(a["exit"]) | set(b["exit"])}
    return {"tf": a["tf"], "entry": json.loads(json.dumps(ent)), "exit": json.loads(json.dumps(ex))}


def evolve(data: dict, seed: Seed, rnd=None, pop: int = 40, max_gens: int = 60, patience: int = 8,
           budget_s: float = 90, min_trades: int = 5, ancestors: list | None = None, st: dict | None = None) -> dict:
    """Breed the best recipe for one ticker. data: {tf: bars}. Returns the winner and the evolution log."""
    rnd = rnd or random.Random()
    st = st or backtest.settings()
    if seed.tf not in data:
        raise ValueError(f"no {seed.tf} bars in the archive for this ticker")
    ms = recipes.Multi(data, seed.tf)
    n = len(ms.b.bars)
    lo = backtest.WARMUP
    if n - lo < 80:
        raise ValueError(f"only {n} {seed.tf} bars: too little history to evolve on")
    split = lo + int((n - lo) * (1 - backtest.OOS_FRACTION))
    kw = dict(oath=st["oath"], min_lock_pct=st["min_lock_pct"], cost_bps=st["cost_bps"], series=ms)
    cache = {}

    def fit(r):
        try:
            r = recipes.validate(r)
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
        if a.get("tf", "1d") == seed.tf:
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
    for r, f, trades in finals:
        if trades < min_trades:
            continue
        res = backtest.evaluate(r, data, st, series=ms)
        if not res:
            continue
        key = (res["out_of_sample"]["score"], res["full"]["score"])
        if best_key is None or key > best_key:
            best, best_key = (r, res), key
    if best is None and finals:                           # nothing traded enough: take the fittest anyway
        r = finals[0][0]
        best = (r, backtest.evaluate(r, data, st, series=ms))
    return {"recipe": best[0] if best else None, "result": best[1] if best else None,
            "generations": gen, "evaluated": len(cache), "fitness_by_generation": log,
            "seconds": round(time.time() - t0, 1), "families": seed.families, "tf": seed.tf,
            "filters": seed.filters, "style": seed.style,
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
