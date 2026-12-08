"""The Fox's sector scanner: ranks the 63-ticker universe and its sectors, finds setups.

Per ticker (daily bars, ~1 year, + today's live bar):
  dip_bounce      >= dip% below the 20-day high and trading above yesterday's high (the classic entry)
  breakout        new 20-day high on >= volume_mult x average volume, Supertrend up
  trend_pullback  uptrend pulled back to the 20-day EMA and bounced
  reversal        sold off hard, RSI was oversold and is turning up, stopped making new lows,
                  back above the 10-day EMA ("finding support")
  strong_trend    a strong uptrend with no dip needed: strong_up (or up with ADX >= min_adx), above the 20- and
                  50-day EMAs with the 20 over the 50, Supertrend up, beating the benchmark over 20 days, RSI not
                  stretched (scanner.strong_trend)
  momentum        relative strength vs the benchmark (20/60 days), volume surge
Per sector (non-leveraged members; leveraged-only sectors de-levered):
  uptrend score from relative strength + breadth of uptrends -> rank and state:
  leading / strong / neutral / weak / sold_off / finding_support

  python -m dreadfox.scanner scan       refresh (robin_stocks) and save state/scanner.json
  python -m dreadfox.scanner board      print the board (refreshes if older than 30 min)
"""
import json
import re
import sys
from datetime import datetime, timezone

from dreadfox import game, indicators as I, signals

BOARD = game.STATE / "scanner.json"
TIMEFRAMES = (("1d", 1), ("1w", 5), ("1m", 20), ("3m", 60))   # trading days (1d = today vs the prior close)


def _ret(bars: list, n: int) -> float | None:
    if len(bars) <= n:
        return None
    return (float(bars[-1]["close"]) / float(bars[-1 - n]["close"]) - 1) * 100


def ticker_scan(bars: list, bench: list, cfg: dict) -> dict | None:
    """Pure: every signal for one ticker. bars include today's (live) bar last."""
    sc, strat, pat = cfg.get("scanner", {}), cfg["strategy"], cfg.get("patience", {})
    th = I.trend_health(bars, pat)
    if not th:
        return None
    closes = [float(b["close"]) for b in bars]
    last = closes[-1]
    lb = sc.get("rs_lookbacks", [20, 60])
    rs = {f"rs{n}": (round(_ret(bars, n) - _ret(bench, n), 2) if _ret(bars, n) is not None and
                     _ret(bench, n) is not None else None) for n in lb}
    vols = [float(b.get("volume") or 0) for b in bars[-21:-1]]
    avgv = sum(vols) / len(vols) if vols else 0
    vol_ratio = round(float(bars[-1].get("volume") or 0) / avgv, 2) if avgv else None
    setups = []
    dip = signals.entry_signal(bars[:-1], last, strat)
    if dip.get("signal"):
        setups.append({"type": "dip_bounce", "reason": f"dip {dip['dip_pct']}% below the 20-day high, above yesterday's high"})
    bo = sc.get("breakout", {})
    prior_high = max(float(b["high"]) for b in bars[-1 - bo.get("lookback", 20):-1])
    if last > prior_high and th["supertrend"]["direction"] == 1 and (vol_ratio or 0) >= bo.get("volume_mult", 1.5):
        setups.append({"type": "breakout", "reason": f"new {bo.get('lookback', 20)}-day high on {vol_ratio}x volume"})
    pb = sc.get("pullback", {})
    if th["trend"] in ("up", "strong_up") and th["low"] <= th["ema20"] * (1 + pb.get("ema20_touch_pct", 1.0) / 100) \
            and last > th["ema20"] and last > th["prev_close"]:
        setups.append({"type": "trend_pullback", "reason": f"{th['trend']} trend, bounced off the 20-day EMA {th['ema20']:.2f}"})
    tr = sc.get("strong_trend", {})
    if tr.get("enabled", True) and (th["trend"] == "strong_up" or (th["trend"] == "up" and (th["adx"] or 0) >= tr.get("min_adx", 25))) \
            and last > th["ema20"] > th["ema50"] and th["supertrend"]["direction"] == 1 \
            and (rs.get("rs20") if rs.get("rs20") is not None else -1e9) >= tr.get("min_rs20", 0.0) \
            and (th["rsi"] or 0) <= tr.get("max_rsi", 75):
        setups.append({"type": "strong_trend", "reason": f"{th['trend']} trend (ADX {th['adx']}, RSI {th['rsi']}), "
                                                         f"above the 20/50-day EMAs, {rs['rs20']:+.1f}% vs the benchmark "
                                                         f"over 20 days"})
    rv = sc.get("reversal", {})
    r60 = _ret(bars, 60)
    look = rv.get("rsi_lookback_days", 10)
    rsis = [I.rsi(closes[:len(closes) - k]) for k in range(look, -1, -1)]
    rsis = [r for r in rsis if r is not None]
    ema10 = I.ema(closes, 10)[-1]
    lows = [float(b["low"]) for b in bars]
    r20 = _ret(bars, 20)
    # sold off: a deep 60-day drop, or a sharp 20-day drop that left it well under the 50-day EMA
    # (measured in ATRs, so calm income ETFs don't count a small dip as a sell-off)
    sold_off = (r60 is not None and r60 <= rv.get("selloff_ret60_pct", -15)) or \
        (r20 is not None and r20 <= rv.get("selloff_ret20_pct", -8) and last < th["ema50"] - 2 * th["atr"])
    if sold_off and rsis and min(rsis) < rv.get("oversold_rsi", 35) and \
            rsis[-1] >= min(rsis) + rv.get("rsi_turn_points", 5) and min(lows[-5:]) > min(lows[-10:-5]) and last > ema10:
        setups.append({"type": "reversal", "reason": f"sold off ({r60:+.1f}% in 60 days), RSI {min(rsis):.0f} -> "
                                                     f"{rsis[-1]:.0f}, higher low, back above the 10-day EMA"})
    score = 50 + max(-20, min(20, (rs.get("rs20") or 0) * 1.5)) + (10 if th["trend"] == "strong_up" else 0) \
        + (10 if (vol_ratio or 0) >= sc.get("volume_surge_mult", 2.0) else 0)
    mtf = {}                                           # every timeframe: return and vs the benchmark
    for name, n in TIMEFRAMES:
        r_, b_ = _ret(bars, n), _ret(bench, n)
        mtf[name] = {"ret": None if r_ is None else round(r_, 2),
                     "rs": None if r_ is None or b_ is None else round(r_ - b_, 2)}
    return {"last": round(last, 4), "trend": th["trend"], "arrow": I.ARROW[th["trend"]], "adx": th["adx"], "mtf": mtf,
            "rsi": th["rsi"], "atr_pct": th["atr_pct"], "ret20": _ret(bars, 20) and round(_ret(bars, 20), 2),
            "ret60": r60 and round(r60, 2), **rs, "vol_ratio": vol_ratio, "setups": setups,
            "score": round(score, 1), "sold_off": bool(sold_off)}


def leverage_factor(sym: str) -> float:
    """2 or 3 for leveraged ETFs (from Robinhood's description), negative for inverse; 1 otherwise."""
    cache = json.loads((game.STATE / "classify_cache.json").read_text()) if (game.STATE / "classify_cache.json").exists() else {}
    d = ((cache.get(sym) or {}).get("f") or {}).get("description") or ""
    m = re.search(r"\(?(-?)\s*([23](?:\.\d)?)x\)?", d)
    f = float(m.group(2)) if m else 2.0
    inv = bool(m and m.group(1)) or "inverse" in d.lower() or "ultrashort" in d.lower()
    return -f if inv else f


def sector_scan(rows: dict, cfg: dict) -> dict:
    """Pure: rank sectors from their tickers' scans. rows {sym: ticker_scan + asset info}."""
    sc = cfg.get("scanner", {})
    by = {}
    for sym, r in rows.items():
        by.setdefault(r["sector"], []).append((sym, r))
    out = {}
    for sec, items in by.items():
        core = [(s, r) for s, r in items if not (r["leveraged"] or r["inverse"])]
        delev = False
        if not core:                                   # leveraged-only sector: use longs, de-levered
            core = [(s, {**r, "rs20": (r["rs20"] or 0) / abs(r["lev"]), "rs60": (r["rs60"] or 0) / abs(r["lev"])})
                    for s, r in items if r["leveraged"] and not r["inverse"]]
            delev = True
        if not core:
            continue
        n = len(core)
        mean = lambda k: sum((r.get(k) or 0) for _, r in core) / n
        up_share = sum(1 for _, r in core if r["trend"] in ("up", "strong_up")) / n
        rev_share = sum(1 for _, r in core if any(x["type"] == "reversal" for x in r["setups"])) / n
        sold_share = sum(1 for _, r in core if r["sold_off"]) / n
        score = mean("rs20") * 0.6 + mean("rs60") * 0.4 + up_share * 20
        tf = {}
        for name, _ in TIMEFRAMES:                       # the sector on every timeframe (leveraged members de-levered)
            vals = [(r.get("mtf") or {}).get(name, {}) for _, r in core]
            lev = [abs(r.get("lev") or 1) if delev else 1 for _, r in core]
            rets = [v["ret"] / l for v, l in zip(vals, lev) if v.get("ret") is not None]
            rss = [v["rs"] / l for v, l in zip(vals, lev) if v.get("rs") is not None]
            tf[name] = {"ret": round(sum(rets) / len(rets), 2) if rets else None,
                        "rs": round(sum(rss) / len(rss), 2) if rss else None}
        out[sec] = {"members": len(items), "scored_on": n, "delevered": delev, "rs20": round(mean("rs20"), 2),
                    "rs60": round(mean("rs60"), 2), "uptrend_share": round(up_share, 2),
                    "reversal_share": round(rev_share, 2), "sold_off_share": round(sold_share, 2),
                    "score": round(score, 2), "tf": tf}
    ranked = sorted(out, key=lambda s: -out[s]["score"])
    for name, _ in TIMEFRAMES:                           # rank on each timeframe, then the combined rank
        order = sorted((s for s in out if out[s]["tf"][name]["rs"] is not None), key=lambda s: -out[s]["tf"][name]["rs"])
        for i, s in enumerate(order, 1):
            out[s]["tf"][name]["rank"] = i
    for s in out:
        rks = [out[s]["tf"][n]["rank"] for n, _ in TIMEFRAMES if out[s]["tf"][n].get("rank")]
        out[s]["mtf_avg_rank"] = round(sum(rks) / len(rks), 2) if rks else None
    for i, s in enumerate(sorted(out, key=lambda s: out[s]["mtf_avg_rank"] or 99), 1):
        out[s]["mtf_rank"] = i
    rv = sc.get("reversal", {})
    for i, sec in enumerate(ranked, 1):
        r = out[sec]
        r["rank"] = i
        if r["sold_off_share"] >= 0.5 and r["reversal_share"] >= rv.get("min_sector_share", 0.3):
            r["state"] = "finding_support"
        elif r["sold_off_share"] >= 0.5:
            r["state"] = "sold_off"
        elif r["uptrend_share"] >= 0.6 and r["score"] > 0 and i <= 3:
            r["state"] = "leading"
        elif r["uptrend_share"] >= 0.5 and r["score"] > 0:
            r["state"] = "strong"
        elif r["score"] < -5:
            r["state"] = "weak"
        else:
            r["state"] = "neutral"
    return {s: out[s] for s in ranked}


def _today_bars(rh, symbols: list) -> dict:
    """Today's open/high/low/volume from Robinhood fundamentals (batched) for the live bar."""
    out = {}
    for i in range(0, len(symbols), 20):
        for f in rh.get_fundamentals(symbols[i:i + 20]) or []:
            if f and f.get("symbol") and f.get("high"):
                out[f["symbol"].upper()] = {"open": float(f.get("open") or 0), "high": float(f["high"]),
                                            "low": float(f.get("low") or 0), "volume": float(f.get("volume") or 0)}
    return out


def scan(rh=None, live: dict | None = None) -> dict:
    """Refresh the board: bars (cached hourly) + today's live bar for every enabled ticker."""
    c = game.cfg()
    sc = c.get("scanner", {})
    if rh is None:
        import rh_individual.broker as broker
        broker.login()
        rh = broker.rh
    syms = sorted(t for t, a in c["assets"].items() if a.get("enabled", True))
    bench_sym = sc.get("benchmark", "SPY")
    bars = I.bars_for(syms + [bench_sym], rh)
    if live is None:
        live = {}
        for i in range(0, len(syms) + 1, 20):
            for q in rh.get_quotes((syms + [bench_sym])[i:i + 20]) or []:
                if q:
                    live[q["symbol"]] = float(q.get("last_trade_price") or 0)
    today = _today_bars(rh, syms + [bench_sym])
    date_today = datetime.now(timezone.utc).date().isoformat()

    def live_bars(s):
        b = bars.get(s, [])
        if not b or s not in live or not live[s]:
            return b
        b = I.with_live(b, live[s])
        t = today.get(s)
        if t and b[-1]["date"] == date_today:
            b[-1].update({"open": t["open"] or b[-1]["open"], "high": max(t["high"], live[s]),
                          "low": min(t["low"] or live[s], live[s]), "volume": t["volume"]})
        return b
    bench = live_bars(bench_sym)
    rows = {}
    for s in syms:
        b = live_bars(s)
        r = ticker_scan(b, bench, c) if b else None
        if not r:
            continue
        info = game.asset_info(s, c)
        rows[s] = {**r, "sector": info["sector"], "element": info["element"], "icon": info["element_icon"],
                   "group": c["assets"][s].get("group", ""), "item_type": info["item_type"],
                   "leveraged": info["leveraged"], "inverse": info["inverse"],
                   "lev": leverage_factor(s) if (info["leveraged"] or info["inverse"]) else 1.0}
    sectors = sector_scan(rows, c)
    for s, r in rows.items():                          # sector context bonus on each setup score
        st = sectors.get(r["sector"], {})
        bonus = {"leading": 15, "strong": 8, "finding_support": 8}.get(st.get("state"), 0)
        r["score"] = round(r["score"] + bonus, 1)
        for x in r["setups"]:
            x["score"] = r["score"] + (5 if x["type"] in ("breakout", "trend_pullback", "strong_trend") and st.get("state") in
                                       ("leading", "strong") else 0) + \
                (5 if x["type"] == "reversal" and st.get("state") == "finding_support" else 0)
    setups = sorted(({"symbol": s, "sector": r["sector"], "icon": r["icon"], **x}
                     for s, r in rows.items() for x in r["setups"]), key=lambda x: -x["score"])
    board = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "benchmark": bench_sym,
             "sectors": sectors, "setups": setups, "tickers": rows}
    game.STATE.mkdir(exist_ok=True)
    BOARD.write_text(json.dumps(board, indent=1, ensure_ascii=False))
    return board


def load(max_age_min: float = 30, rh=None) -> dict:
    if BOARD.exists():
        b = json.loads(BOARD.read_text())
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(b["ts"])).total_seconds() / 60
        if age <= max_age_min:
            return b
    try:
        return scan(rh)
    except Exception as e:
        if BOARD.exists():
            return {**json.loads(BOARD.read_text()), "stale": f"{type(e).__name__}: {e}"}
        raise


def render(b: dict, n: int = 15) -> str:
    lines = [f"Scanner board · {b['ts'][:16].replace('T', ' ')} UTC · vs {b['benchmark']}", "", "SECTORS"]
    c = game.cfg()
    for sec, r in b["sectors"].items():
        icon = c.get("elements", {}).get(sec, {}).get("icon", "·")
        lines.append(f" {r['rank']:2}. {icon} {sec:22} {r['state']:16} score {r['score']:+7.2f}  RS20 {r['rs20']:+6.2f}"
                     f"  RS60 {r['rs60']:+7.2f}  uptrend {r['uptrend_share']:.0%}  support {r['reversal_share']:.0%}"
                     + ("  (de-levered)" if r["delevered"] else ""))
        if r.get("tf"):
            lines.append("      vs " + b["benchmark"] + ": " + "  ".join(
                f"{n} {r['tf'][n]['rs']:+.1f}% (#{r['tf'][n].get('rank', '-')})" if r["tf"][n]["rs"] is not None
                else f"{n} -" for n, _ in TIMEFRAMES) + f"  · combined #{r.get('mtf_rank')}")
    lines += ["", f"TOP SETUPS ({len(b['setups'])} found)"]
    for x in b["setups"][:n]:
        lines.append(f"  {x['score']:5.1f}  {x['icon']} {x['symbol']:5} {x['type']:15} {x['reason']}")
    return "\n".join(lines)


def main(argv):
    if argv[:1] == ["scan"]:
        print(render(scan()))
        return 0
    if argv[:1] == ["board"]:
        print(render(load()))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
