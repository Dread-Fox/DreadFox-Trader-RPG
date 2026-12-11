"""Live charts of the active enchanted items (the Inventory page, both apps).

For one item ON a ticker: the bars the item watcher reads right now (the archive + Robinhood's latest window,
completed bars only), the item's backtest replayed on them (every buy ▲ and sell ▼), every indicator its rules
read (price-scale ones over the price, the others in their own panes with their thresholds), each rule's
true/false state bar by bar, and the live state of every rule at the last closed bar: the item's calculus.

  python -m dreadfox.item_chart                list the active items
  python -m dreadfox.item_chart GID SYM [N]    the chart's data as JSON (N bars, default 240)
"""
import json
import sys
import time
from datetime import datetime, timezone

from dreadfox import backtest, gadgets, recipes, ta

COLORS = ["#6aa8e8", "#e0904a", "#c77dff", "#7ed957", "#f2c94c", "#ff6b9a", "#4fd1c5", "#b0a8ff"]
_CACHE: dict = {}                       # (gid, sym, n) -> (ts, view)
CACHE_S = 50


def active() -> list:
    """The enchanted items ON a ticker now: [{gid, symbol, title, kind, tf, lore, champion, open_trade, now}]."""
    from dreadfox import gadget_exec, kinds
    out = []
    for it in gadgets.catalog(None, gadget_exec.open_trades()):
        for t in it["tickers"]:
            if t["on"]:
                out.append({"gid": it["gid"], "symbol": t["symbol"], "title": it["title"], "kind": it.get("kind"),
                            "icon": kinds.icon(it.get("kind"), "✦"), "tf": it["tf"], "lore": it.get("lore", ""),
                            "champion": t["champion"], "open_trade": t["open_trade"],
                            "since": t.get("since"), "score": t.get("score"), "trades": t.get("trades")})
    return sorted(out, key=lambda x: (x["open_trade"] is None, x["symbol"]))


# ---------------- what a rule reads ----------------

def _r(ind: str, **ps) -> dict | None:
    try:
        return recipes._ref({"ind": ind, **ps})
    except (ValueError, KeyError):
        return None


def refs(c: dict) -> tuple[list, list]:
    """(indicator refs a condition reads, threshold levels for its pane)."""
    b = c["block"]
    kids = recipes.children(c)
    if kids:
        rs, ls = [], []
        for x in kids:
            a, l_ = refs(x)
            rs += a
            ls += l_
        return rs, ls
    if b == "compare":
        rs = [c["left"]] + ([c["right"]] if isinstance(c["right"], dict) else [])
        return rs, ([] if isinstance(c["right"], dict) else [float(c["right"]) / (c["left"].get("scale") or 1)])
    if b == "trend":
        return [c["ind"]], []
    m = {"rsi_below": lambda: ([_r("rsi", period=c["period"])], [c["level"]]),
         "rsi_above": lambda: ([_r("rsi", period=c["period"])], [c["level"]]),
         "ema_cross_up": lambda: ([_r("ema", period=c["fast"]), _r("ema", period=c["slow"])], []),
         "ema_cross_down": lambda: ([_r("ema", period=c["fast"]), _r("ema", period=c["slow"])], []),
         "price_above_ema": lambda: ([_r("ema", period=c["period"])], []),
         "price_below_ema": lambda: ([_r("ema", period=c["period"])], []),
         "ema_rising": lambda: ([_r("ema", period=c["period"])], []),
         "pullback_to_ema": lambda: ([_r("ema", period=c["period"])], []),
         "macd_cross_up": lambda: ([_r("macd_hist")], [0]),
         "macd_cross_down": lambda: ([_r("macd_hist")], [0]),
         "adx_above": lambda: ([_r("adx", period=c["period"])], [c["level"]]),
         "adx_below": lambda: ([_r("adx", period=c["period"])], [c["level"]]),
         "supertrend_up": lambda: ([_r("supertrend", period=c["period"], mult=c["mult"])], [0]),
         "supertrend_down": lambda: ([_r("supertrend", period=c["period"], mult=c["mult"])], [0]),
         "volume_surge": lambda: ([_r("volume"), _r("volume_sma", period=c["lookback"])], []),
         "breakout_high": lambda: ([_r("donchian_high", period=c["lookback"])], []),
         "breakdown_low": lambda: ([_r("donchian_low", period=c["lookback"])], []),
         "dip_from_high": lambda: ([_r("donchian_high", period=c["lookback"])], []),
         "fox_breakout": lambda: ([_r("donchian_high", period=c["lookback"]), _r("supertrend")], []),
         "fox_pullback": lambda: ([_r("ema", period=20)], []),
         "fox_dip": lambda: ([_r("donchian_high", period=20)], []),
         "fox_reversal": lambda: ([_r("rsi", period=14), _r("ema", period=10)], [c.get("oversold", 35)]),
         "rsi_pullback_uptrend": lambda: ([_r("ema", period=c["trend"]), _r("rsi", period=c["period"])],
                                          [c["level"]])}
    if b in m:
        rs, ls = m[b]()
        return [x for x in rs if x], ls
    if b.startswith("pivot_"):
        ps = {k: c[k] for k in ("period", "style", "session") if k in c}
        return [x for x in (_r("pivot_p", **ps), _r("pivot_r1", **ps), _r("pivot_s1", **ps)) if x], []
    if b.startswith("fib_"):
        ps = {k: c[k] for k in ("lookback", "direction", "session") if k in c}
        return [x for x in (_r("fib_level", level=lv, **ps) for lv in (2, 3, 4)) if x], []
    return [], []


def _name(r: dict) -> str:
    ps = [f"{v:g}" for k, v in r.items() if k not in ("ind", "scale")]
    return (f"{r['scale']:g}×" if r.get("scale") else "") + r["ind"] + (f"({','.join(ps)})" if ps else "")


def _key(r: dict) -> str:
    return json.dumps(r, sort_keys=True)


def _fmt(v) -> str:
    if v is None:
        return "–"
    if isinstance(v, bool):
        return "yes" if v else "no"
    a = abs(v)
    return f"{v:,.0f}" if a >= 10000 else f"{v:.2f}" if a >= 1 else f"{v:.4f}"


# ---------------- the chart ----------------

def _data(rec: dict, sym: str) -> dict:
    """The backtest's data with the item watcher's freshest bars merged in (completed bars only)."""
    from dreadfox import gadget_exec
    data = backtest.data_for(sym, recipes.timeframes(rec))
    try:
        live = gadget_exec._data(rec, sym, time.time(), {})
    except Exception:
        live = {}
    ext = rec.get("session") == "24h"
    for tf, b in live.items():
        if b:
            data[f"24h:{tf}" if ext and tf != "1d" else tf] = b
    return data


def _value(ms, r: dict, tf: str, i: int):
    j = ms.idx(tf, i)
    if j is None:
        return None
    v = ms.S[tf].ind(r)
    return v[j] if j < len(v) else None


def _live_words(ms, c: dict, i: int) -> str:
    """The rule's numbers at bar i, e.g. "rsi(14) 27.31 < 30"."""
    b = c["block"]
    tf = c.get("tf") or ms.base
    if b == "compare":
        a = _value(ms, c["left"], tf, i)
        rt = _value(ms, c["right"], tf, i) if isinstance(c["right"], dict) else c["right"]
        rn = _name(c["right"]) + " " if isinstance(c["right"], dict) else ""
        return f"{_name(c['left'])} {_fmt(a)} {c['op']} {rn}{_fmt(rt)}"
    if b == "trend":
        j = ms.idx(tf, i)
        v = ms.S[tf].ind(c["ind"]) if tf in ms.S else []
        if j is None or j < c["bars"] or j >= len(v):
            return f"{_name(c['ind'])}: not enough bars"
        a, z = v[j], v[j - c["bars"]]
        return (f"{_name(c['ind'])} {_fmt(z)} → {_fmt(a)} over {c['bars']} bars (needs {c['dir']})"
                if a is not None and z is not None else f"{_name(c['ind'])}: –")
    kids = recipes.children(c)
    if kids:
        def mark(x):
            try:
                return "✓" if ms.check(x, i) else "✗"
            except Exception:
                return "?"
        inner = "; ".join(f"{mark(x)} {_live_words(ms, x, i) or recipes.cond_words(x)}" for x in kids)
        head = {"any": "any of", "all": "all of", "not": "NOT", "within": f"within {c.get('bars')} bars",
                "held_for": f"held {c.get('bars')} bars"}.get(b, b)
        return f"{head}: [{inner}]"
    rs, ls = refs(c)
    if rs:
        return ", ".join(f"{_name(r)} {_fmt(_value(ms, r, tf, i))}" for r in rs[:3]) + (
            f" (level {', '.join(_fmt(x) for x in ls)})" if ls else "")
    return ""


def chart(gid: str, sym: str, n: int = 240) -> dict:
    """Everything the Inventory's live chart draws for item gid on sym (last n bars of its timeframe)."""
    sym = sym.upper()
    n = max(60, min(int(n), 1500))
    k = (gid, sym, n)
    hit = _CACHE.get(k)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    from dreadfox import gadget_exec
    d = gadgets.load()
    if gid not in d["recipes"]:
        raise KeyError(f"no enchanted item {gid}")
    rec = d["recipes"][gid]["recipe"]
    base = rec.get("tf", "1d")
    data = _data(rec, sym)
    st = backtest.settings()
    hours = backtest.hours_of(rec, st)
    ms = backtest.series_for(data, rec, base, hours)
    if len(ms.b.bars) < backtest.WARMUP + 2:
        raise ValueError(f"not enough {base} bars for {sym} yet")
    m = backtest.run(rec, data, start=backtest.WARMUP, oath=st["oath"], min_lock_pct=st["min_lock_pct"],
                     cost_bps=st["cost_bps"], series=ms, keep_curve=True, hours=hours,
                     ext_cost_bps=st.get("ext_cost_bps", 0.0))
    S = ms.b
    N = len(S.bars)
    lo = max(0, N - n)
    idx = list(range(lo, N))

    # every rule: entries (with their votes), exit signals, armed sells split into their two halves
    rules = []
    ex = rec["exit"]
    k_ = 0
    for c in rec["entry"]:
        tf = recipes.cond_tf(c, base)
        if rec.get("agree"):
            role = f"{tf} vote"
        elif tf != base:
            role = f"Trend filter ({tf})"
        else:
            k_ += 1
            role = f"Entry {k_}"
        rules.append({"role": role, "side": "buy", "c": c})
    for c in ex.get("exit_on") or []:
        if c["block"] == "armed":
            rules.append({"role": "Exit (arms it)", "side": "sell", "c": {"block": "all", "of": c["arm"]}})
            rules.append({"role": "Exit (then sells)", "side": "sell", "c": {"block": "all", "of": c["then"]}})
        else:
            rules.append({"role": "Exit signal", "side": "sell", "c": c})
    for c in ex.get("scale_out_on") or []:
        rules.append({"role": "Scale out", "side": "sell", "c": c})

    def state(c, i):
        try:
            return bool(ms.check(c, i))
        except Exception:
            return None

    conds = []
    for r in rules:
        c = r["c"]
        conds.append({"role": r["role"], "side": r["side"], "tf": recipes.cond_tf(c, base),
                      "words": recipes.cond_words(c), "states": [state(c, i) for i in idx],
                      "now": state(c, N - 1), "live": _live_words(ms, c, N - 1)})
    entry_states = []
    for i in idx:
        try:
            entry_states.append(bool(ms.entry(rec, i)))
        except Exception:
            entry_states.append(None)

    # indicator series: price-scale ones over the price, the rest in panes (one per indicator family)
    overlays, panes, seen = [], [], {}
    col = 0
    for r in rules:
        rs, levels = refs(r["c"])
        tf = recipes.cond_tf(r["c"], base)
        mine, keys = [], []
        for ref in rs:
            if ref["ind"] == "close":
                continue
            kind = ta.IND[ref["ind"]][1]
            kk = _key(ref) + tf
            if kk not in seen:
                name = _name(ref) + (f" [{tf}]" if tf != base else "")
                seen[kk] = {"name": name, "color": COLORS[col % len(COLORS)],
                            "data": [_value(ms, ref, tf, i) for i in idx]}
                col += 1
                if kind == "price":
                    overlays.append(seen[kk])
            if kind != "price" and kk not in keys:
                keys.append(kk)
                mine.append(seen[kk])
        if not keys:
            continue
        # one pane per rule; a rule reading the same indicators as an earlier pane adds its thresholds there
        p = next((x for x in panes if set(keys) <= x["keys"]), None)
        if p is None:
            p = {"name": "", "series": [], "levels": [], "keys": set(), "rules": []}
            panes.append(p)
        p["series"] += [x for x in mine if x not in p["series"]]
        p["keys"] |= set(keys)
        p["levels"] = sorted(set(p["levels"]) | {round(float(x), 4) for x in levels})
        p["rules"].append(r["role"])
        p["name"] = " · ".join(p["rules"]) + ": " + ", ".join(x["name"] for x in p["series"])
    for p in panes:
        p.pop("keys")

    # the backtest's trades inside the window
    marks = []
    for t in m["trade_list"]:
        for i_, px, kind in ((t["i_in"], t["px_in"], "buy"), (t["i_out"], t["px_out"], "sell")):
            if lo <= i_ < N:
                marks.append({"i": i_ - lo, "px": px, "kind": kind})
    if m.get("open_at") and lo <= m["open_at"]["i"] < N:
        marks.append({"i": m["open_at"]["i"] - lo, "px": m["open_at"]["px"], "kind": "buy"})

    # the live trade, if the item holds one: its entry and its exit levels
    lines = []
    tr = next((t for t in gadget_exec.open_trades() if t["gid"] == gid and t["symbol"] == sym), None)
    if tr:
        e = float(tr["entry"])
        lines.append({"name": f"bought {e:.2f}", "px": e, "color": "#7ed957"})
        if ex.get("target_pct"):
            lines.append({"name": f"target +{ex['target_pct']:g}%", "px": e * (1 + ex["target_pct"] / 100),
                          "color": "#f2c94c"})
        if ex.get("stop_pct"):
            lines.append({"name": f"stop -{ex['stop_pct']:g}%" + (" (the Oath holds it above cost)" if st["oath"]
                                                                  else ""),
                          "px": e * (1 - ex["stop_pct"] / 100), "color": "#e0524a"})
        if ex.get("trail_pct") and tr.get("peak"):
            lines.append({"name": f"trail {ex['trail_pct']:g}% under the peak",
                          "px": float(tr["peak"]) * (1 - ex["trail_pct"] / 100), "color": "#ff6b9a"})

    try:
        from dreadfox import workshop
        s_ = workshop.stats(rec, sym, data).get("strategy", {}).get("full", {})
    except Exception:
        s_ = {}
    last = S.bars[-1]
    view = {"gid": gid, "symbol": sym, "title": rec.get("title") or rec.get("name") or gid, "tf": base,
            "lore": rec.get("lore", ""), "rules_text": recipes.describe(rec), "agree": rec.get("agree"),
            "labels": [S.d[i] for i in idx], "open": [S.o[i] for i in idx], "high": [S.h[i] for i in idx],
            "low": [S.l[i] for i in idx], "close": [S.c[i] for i in idx],
            "overlays": overlays, "panes": panes, "conditions": conds, "entry": entry_states,
            "marks": marks, "lines": lines, "open_trade": tr,
            "stats": {k: s_.get(k) for k in ("trades", "win_rate", "total_return_pct", "buy_hold_pct",
                                              "max_drawdown_pct", "from", "to")},
            "live": {"bar": last["date"], "close": float(last["close"]), "entry_now": entry_states[-1],
                     "exits_now": any(c["now"] for c in conds if c["side"] == "sell"),
                     "checked": datetime.now(timezone.utc).isoformat(timespec="seconds")}}
    _CACHE[k] = (time.time(), view)
    return view


def main(argv):
    if not argv:
        for a in active():
            tr = a["open_trade"]
            print(f"{a['gid']} {a['symbol']:6} {a['title']} [{a['tf']}]"
                  + (f"  open {tr['qty']:g} @ {tr['entry']:.2f}" if tr else ""))
        return 0
    v = chart(argv[0], argv[1], int(argv[2]) if len(argv) > 2 else 240)
    print(json.dumps(v, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
