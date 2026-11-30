"""Replay a gadget recipe over daily bars: honest, deterministic, no look-ahead.

Rules of the replay
- Entry blocks are checked at a day's close; the buy fills at the next day's open.
- Price exits during a day: stop / ATR stop / trailing stop (low touches it; a gap fills at the open)
  and target (high reaches it). If both could fire on one day, the stop is assumed first.
- exit_on blocks and the time stop are checked at the close and sell at the next open.
- Costs: `cost_bps` on each side.
- The Oath of the Iron Purse (oath=True): nothing is sold below cost + min_lock_pct. Loss stops are
  ignored; time / exit_on exits wait until the price is back above the floor; the trailing stop never
  sits below the floor. A position can stay open (marked to market) for a long time: that is the cost
  of the Oath and it shows in drawdown, exposure and the still-open line.
- One position per ticker; returns compound per ticker (all-in), marked to market daily.

  .venv/bin/python -m dreadfox.backtest baseline SYM [SYM...]
  .venv/bin/python -m dreadfox.backtest run '<recipe json>' SYM [SYM...]
"""
import json
import sys
import time

from dreadfox import game, recipes

OOS_FRACTION = 0.3            # the last 30% of history is held out (out-of-sample check)
WARMUP = 60


def settings() -> dict:
    c = game.cfg()
    ip = c.get("iron_purse", {})
    st = c.get("warden", {}).get("study", {})
    return {"oath": bool(ip.get("enabled", True)), "min_lock_pct": float(ip.get("min_lock_pct", 0.5)),
            "cost_bps": float(st.get("cost_bps", 5))}


def run(recipe: dict, data, start: int = 0, end: int | None = None, oath: bool = True,
        min_lock_pct: float = 0.5, cost_bps: float = 5.0, series=None, keep_curve: bool = False) -> dict:
    """Replay one recipe. data: {tf: bars} (or a plain daily bar list); series: a prepared recipes.Multi."""
    base = recipe.get("tf", "1d")
    if series is None:
        series = recipes.Multi(data if isinstance(data, dict) else {"1d": data}, base)
    ms = series
    s = ms.b
    bars = s.bars
    ex = recipe["exit"]
    n = len(bars) if end is None else min(end, len(bars))
    first = max(start, WARMUP)
    k = cost_bps / 10000
    intraday = base != "1d"
    pos, pending_entry, trades, curve = None, False, [], []
    equity, peak_eq, max_dd, days_in, last_mtm = 1.0, 1.0, 0.0, 0, 1.0
    atr14 = s.atr(14)
    for i in range(first, n):
        o, h, l, c = s.o[i], s.h[i], s.l[i], s.c[i]
        session_end = intraday and (i == len(bars) - 1 or s.d[i + 1][:10] != s.d[i][:10])
        if pos is None and pending_entry:
            pos = {"i": i, "date": s.d[i], "cost": o * (1 + k), "px": o, "peak": o, "pending_exit": None,
                   "atr": atr14[i - 1] or 0.0}
        pending_entry = False
        if pos is not None:
            floor = pos["px"] * (1 + min_lock_pct / 100) if oath else None
            out, why = None, ""
            if pos["pending_exit"]:                                  # decided at the previous close
                if floor is None or o >= floor:
                    out, why = o, pos["pending_exit"]
                elif h >= floor:
                    out, why = floor, pos["pending_exit"] + " (at the Oath floor)"
            if out is None:
                stops = []
                if not oath and ex["stop_pct"]:
                    stops.append(pos["px"] * (1 - ex["stop_pct"] / 100))
                if not oath and ex["atr_stop"] and pos["atr"]:
                    stops.append(pos["px"] - ex["atr_stop"] * pos["atr"])
                pp = ex.get("patience")
                if pp and i >= 1 and (a_ := s.atr(14)[i - 1]):     # Hunter's Patience: k x ATR by trend
                    if (pos["peak"] / pos["px"] - 1) * 100 >= pp["act_atr"] * a_ / s.c[i - 1] * 100:
                        k_ = {"strong_up": pp["k_strong"], "up": pp["k_up"], "weakening": pp["k_weak"],
                              "down": pp["k_down"]}.get(s.trend(i - 1), pp["k_up"])
                        t_ = pos["peak"] - k_ * a_
                        stops.append(max(t_, floor) if floor is not None else t_)
                if ex["trail_pct"] and pos["peak"] >= pos["px"] * (1 + ex["trail_after_pct"] / 100):
                    t = pos["peak"] * (1 - ex["trail_pct"] / 100)
                    stops.append(max(t, floor) if floor is not None else t)
                stop = max(stops) if stops else None
                tgt = pos["px"] * (1 + ex["target_pct"] / 100) if ex["target_pct"] else None
                if stop is not None and l <= stop:
                    out, why = min(o, stop), "stop"
                elif tgt is not None and h >= tgt:
                    out, why = max(o, tgt), "target"
                elif ex.get("flat_eod") and session_end and (floor is None or c >= floor):
                    out, why = c, "flat by the close"
            if out is not None:
                ret = out * (1 - k) / pos["cost"] - 1
                equity *= 1 + ret
                trades.append({"in": pos["date"], "out": s.d[i], "ret_pct": round(ret * 100, 2),
                               "bars": i - pos["i"], "why": why, "px_in": round(pos["px"], 4), "px_out": round(out, 4),
                               "i_in": pos["i"], "i_out": i})
                pos = None
            else:
                pos["peak"] = max(pos["peak"], h)
                held = i - pos["i"] + 1
                if not pos["pending_exit"]:
                    if ex["time_stop_bars"] and held >= ex["time_stop_bars"] and not (
                            ex.get("protect_uptrend") and s.trend(i) in ("up", "strong_up")):
                        pos["pending_exit"] = "time stop"
                    elif ex["exit_on"] and any(ms.check(cnd, i) for cnd in ex["exit_on"]):
                        pos["pending_exit"] = "exit signal"
        if pos is None and i < n - 1 and ms.all(recipe["entry"], i):
            pending_entry = True
        mtm = equity * (c * (1 - k) / pos["cost"]) if pos else equity
        days_in += 1 if pos else 0
        peak_eq = max(peak_eq, mtm)
        max_dd = max(max_dd, (peak_eq - mtm) / peak_eq * 100)
        last_mtm = mtm
        if keep_curve:
            curve.append((s.d[i], round((mtm - 1) * 100, 3), round((c / s.c[first] - 1) * 100, 3), c))
    span = max(1, n - first)
    rets = [t["ret_pct"] for t in trades]
    wins = [r for r in rets if r > 0]
    gross_win, gross_loss = sum(wins), -sum(r for r in rets if r <= 0)
    bh = (s.c[n - 1] / s.c[first] - 1) * 100 if n > first else 0.0
    open_ = None
    if pos:
        open_ = {"in": pos["date"], "bars": n - 1 - pos["i"],
                 "unrealized_pct": round((s.c[n - 1] * (1 - k) / pos["cost"] - 1) * 100, 2)}
    return {"trades": len(trades), "win_rate": round(len(wins) / len(rets) * 100, 1) if rets else None,
            "avg_trade_pct": round(sum(rets) / len(rets), 2) if rets else None,
            "net_closed_pct": round(sum(rets), 2),
            "total_return_pct": round((last_mtm - 1) * 100, 2) if n > first else 0.0,
            "max_drawdown_pct": round(max_dd, 2), "exposure_pct": round(days_in / span * 100, 1),
            "avg_bars": round(sum(t["bars"] for t in trades) / len(trades), 1) if trades else None,
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
            "buy_hold_pct": round(bh, 2), "open": open_,
            "from": s.d[first] if n > first else None, "to": s.d[n - 1] if n else None,
            "trade_list": trades, **({"curve": curve, "open_at": pos and {"i": pos["i"], "px": pos["px"]}}
                                     if keep_curve else {})}


_STUCK_W = None


def stuck_weight() -> float:
    """How much a loss still open at the end counts (warden.study.stuck_weight; 1 = in full). Under the Oath an
    item never sells below cost, so an unclosed loss is a real loss the win rate hides."""
    global _STUCK_W
    if _STUCK_W is None:
        _STUCK_W = float(game.cfg().get("warden", {}).get("study", {}).get("stuck_weight", 1.0))
    return _STUCK_W


def score(m: dict) -> float:
    """One number to rank results: return, penalised for drawdown and for being stuck under water."""
    stuck = min(0.0, (m.get("open") or {}).get("unrealized_pct", 0.0))
    return round(m["total_return_pct"] - 0.5 * m["max_drawdown_pct"] + stuck_weight() * stuck, 2)


def start_index(series, since: str | None) -> int:
    """First base bar on/after the date `since` (YYYY-MM-DD), to compare recipes on the same window."""
    if not since:
        return 0
    d = series.b.d
    return next((i for i, x in enumerate(d) if x[:10] >= since[:10]), len(d))


def evaluate(recipe: dict, data, st: dict | None = None, series=None, since: str | None = None,
             min_bars: int = 40) -> dict | None:
    """Full, in-sample and out-of-sample results on one ticker (None if too little data).
    data: {tf: bars} or a daily bar list. since: only judge bars from this date (same window as a rival)."""
    st = st or settings()
    ms = series or recipes.Multi(data if isinstance(data, dict) else {"1d": data}, recipe.get("tf", "1d"))
    n = len(ms.b.bars)
    lo = max(WARMUP, start_index(ms, since))
    if n - lo < min_bars:
        return None
    split = lo + int((n - lo) * (1 - OOS_FRACTION))
    kw = dict(oath=st["oath"], min_lock_pct=st["min_lock_pct"], cost_bps=st["cost_bps"], series=ms)
    full = run(recipe, None, start=lo, **kw)
    ins = run(recipe, None, start=lo, end=split, **kw)
    oos = run(recipe, None, start=split, **kw)
    for m in (ins, oos):
        m.pop("trade_list", None)
    for m in (full, ins, oos):
        m["score"] = score(m)
    full["recent_trades"] = full.pop("trade_list")[-5:]
    return {"full": full, "in_sample": ins, "out_of_sample": oos}


def fox_classic(c: dict | None = None, **tune) -> dict:
    """The Fox's own rules as a recipe (Fox Classic): his four daily setups as alternatives (dip-bounce,
    breakout, trend pullback, reversal), exits by Hunter's Patience (ATR trail scaled by trend, after a
    1x ATR gain, never below the Oath floor), time stop skipped in an uptrend. Config values by default;
    `tune` overrides them (per-ticker tuning). Portfolio rules (War Council budgets, slots, exposure ceiling,
    wards) and the separate skills (Quick Strikes, Tide Harvest, pyramid adds, stretch partials) are not
    part of a per-ticker backtest."""
    c = c or game.cfg()
    s, sc, pa = c["strategy"], c.get("scanner", {}), c.get("patience", {})
    bo, pb, rv, kt = sc.get("breakout", {}), sc.get("pullback", {}), sc.get("reversal", {}), pa.get("k_by_trend", {})
    v = {"dip_pct": s["dip_pct_below_20d_high"], "bo_lookback": bo.get("lookback", 20),
         "bo_volume_mult": bo.get("volume_mult", 1.5), "pb_touch_pct": pb.get("ema20_touch_pct", 1.0),
         "rv_selloff60": rv.get("selloff_ret60_pct", -15), "rv_selloff20": rv.get("selloff_ret20_pct", -8),
         "rv_oversold": rv.get("oversold_rsi", 35), "rv_look": rv.get("rsi_lookback_days", 10),
         "rv_turn": rv.get("rsi_turn_points", 5), "act_atr": pa.get("activate_atr_mult", 1.0),
         "k_strong": kt.get("strong_up", 3.0), "k_up": kt.get("up", 2.5), "k_weak": kt.get("weakening", 1.5),
         "k_down": kt.get("down", 1.0), "time_stop_days": s["time_stop_days"],
         "setups": ["dip", "breakout", "pullback", "reversal"], **tune}
    alts = {"dip": {"block": "fox_dip", "dip_pct": v["dip_pct"]},
            "breakout": {"block": "fox_breakout", "lookback": v["bo_lookback"], "volume_mult": v["bo_volume_mult"]},
            "pullback": {"block": "fox_pullback", "touch_pct": v["pb_touch_pct"]},
            "reversal": {"block": "fox_reversal", "selloff60": v["rv_selloff60"], "selloff20": v["rv_selloff20"],
                         "oversold": v["rv_oversold"], "look": v["rv_look"], "turn": v["rv_turn"]}}
    r = recipes.validate({
        "name": "Fox Classic" + (" (tuned)" if tune else ""), "title": "Fox Classic" + (" (tuned)" if tune else ""),
        "idea": "the Fox's own rules", "tf": "1d",
        "entry": [{"block": "any", "of": [alts[k] for k in v["setups"] if k in alts] or [alts["dip"]]}],
        "exit": {"stop_pct": s["initial_stop_pct"], "time_stop_bars": v["time_stop_days"],
                 "protect_uptrend": bool(pa.get("protect_in_uptrend", {}).get("time_stop", True)),
                 "patience": {k: v[k] for k in ("act_atr", "k_strong", "k_up", "k_weak", "k_down")}}})
    r["classic"] = {k: v[k] for k in v}
    return r


baseline_recipe = fox_classic          # the benchmark every new strategy must beat


# ---------------- data: the local bar archive (dreadfox/bars.py) ----------------

def data_for(sym: str, tfs: list | None = None) -> dict:
    """{tf: bars} from the archive for one ticker."""
    from dreadfox import bars as archive
    return {tf: b for tf in (tfs or archive.ORDER) if (b := archive.load(sym, tf))}


def bars(symbols: list, max_age_h: float = 18, rh=None) -> dict:
    """{SYM: daily bars} from the archive (collected first if a ticker has none yet)."""
    from dreadfox import bars as archive
    missing = [x for x in symbols if not archive.load(x, "1d")]
    if missing:
        try:
            archive.collect(missing)
        except Exception as e:
            print(f"backtest: could not collect bars ({type(e).__name__}: {e})", file=sys.stderr)
    return {x: b for x in symbols if (b := archive.load(x, "1d"))}


def main(argv):
    if len(argv) >= 2 and argv[0] in ("baseline", "run"):
        r = baseline_recipe() if argv[0] == "baseline" else recipes.validate(json.loads(argv[1]))
        syms = [x.upper() for x in argv[1 if argv[0] == "baseline" else 2:]]
        print(recipes.describe(r))
        for x in syms:
            res = evaluate(r, data_for(x))
            if not res:
                print(f"{x}: not enough history")
                continue
            f, o = res["full"], res["out_of_sample"]
            print(f"{x}: {f['trades']} trades, win {f['win_rate']}%, total {f['total_return_pct']}% "
                  f"(buy&hold {f['buy_hold_pct']}%), max DD {f['max_drawdown_pct']}%, score {f['score']} | "
                  f"out-of-sample score {o['score']} ({o['trades']} trades)"
                  + (f" | open {f['open']['unrealized_pct']}% for {f['open']['bars']} bars" if f["open"] else ""))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
