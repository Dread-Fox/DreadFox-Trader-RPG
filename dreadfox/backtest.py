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
- Around-the-clock bars (bars.py, extended_hours_indicators): indicators see every bar (pre-market, after-hours,
  overnight), but entries, exit_on and time stops are decided only at bars that END during regular hours, fills
  happen on regular-session bars, and stops / targets / trailing stops only trigger on bars overlapping the
  regular session (an overnight gap fills at the next regular open). The time stop counts decision bars.

  .venv/bin/python -m dreadfox.backtest baseline SYM [SYM...]
  .venv/bin/python -m dreadfox.backtest run '<recipe json>' SYM [SYM...]
"""
import json
import math
import sys
import time

from dreadfox import game, recipes

OOS_FRACTION = 0.3            # the last 30% of history is held out (out-of-sample check)
WARMUP = 60


def settings() -> dict:
    c = game.cfg()
    ip = c.get("iron_purse", {})
    st = c.get("warden", {}).get("study", {})
    lv = c.get("gadgets", {}).get("live", {})
    return {"oath": bool(ip.get("enabled", True)), "min_lock_pct": float(ip.get("min_lock_pct", 0.5)),
            "cost_bps": float(st.get("cost_bps", 5)),
            # when enchanted items may trade (gadgets.live.trade_hours): regular, extended (+ pre-market and
            # after-hours) or 24h (+ the overnight market where the ticker trades in it); off-hours fills cost more
            "trade_hours": str(lv.get("trade_hours", "regular")),
            "ext_cost_bps": float(lv.get("extended_cost_bps", 10))}


def hours_of(recipe: dict, st: dict) -> str:
    """When this strategy's orders may fill: outside regular hours only if it was proven that way (its "hours":
    "24h") and as far as the setting allows (gadgets.live.trade_hours)."""
    return st.get("trade_hours", "regular") if (recipe or {}).get("hours") == "24h" else "regular"


def try_hours(recipe: dict, data, st: dict, res: dict | None = None, series=None, ext_series=None) -> tuple:
    """The same strategy trading regular hours only and trading outside them too (when the setting allows it and
    the strategy is intraday); the better result on the same window wins. (recipe, result, {hours: summary} or
    None when only one was possible). series / ext_series: prepared Multis for the two (evolve)."""
    base = recipe.get("tf", "1d")
    if st.get("trade_hours", "regular") == "regular" or base == "1d" or not isinstance(data, dict) \
            or not data.get(f"24h:{base}"):
        return recipe, res if res is not None else evaluate(recipe, data, st, series=series), None
    reg = recipes.validate({**recipe, "hours": "regular"})
    ext = recipes.validate({**recipe, "hours": "24h"})
    r_reg = res if res is not None and recipe.get("hours") != "24h" else evaluate(reg, data, st, series=series)
    r_ext = evaluate(ext, data, st, series=ext_series)
    got = {k: (r, v) for k, (r, v) in {"regular": (reg, r_reg), "24h": (ext, r_ext)}.items() if v}
    if not got:
        return recipe, None, None
    win = "regular" if "regular" in got else "24h"
    if "24h" in got and "regular" in got:                # the proven way stays unless the other is at least as good
        e, g_ = got["24h"][1], got["regular"][1]          # on the whole history AND out of sample, with no deeper
        stuck = min(0.0, (e["full"].get("open") or {}).get("unrealized_pct", 0.0))   # trade stuck open
        if e["full"]["score"] >= g_["full"]["score"] and e["out_of_sample"]["score"] >= g_["out_of_sample"]["score"] \
                and stuck > -float(game.cfg().get("warden", {}).get("study", {}).get("max_open_loss_pct", 10)):
            win = "24h"
    info = {k: {"score": v["full"]["score"], "oos": v["out_of_sample"]["score"], "trades": v["full"]["trades"],
                "oos_trades": v["out_of_sample"]["trades"]} for k, (_, v) in got.items()}
    return got[win][0], got[win][1], (info if len(got) > 1 else None)


def warmup(ms) -> int:
    """The first bar a replay may trade at: WARMUP bars in. With regular-hours indicators on around-the-clock fill
    bars, WARMUP of the regular bars (the same start as the regular-hours replay)."""
    if getattr(ms, "split", False):
        return next((i for i in range(len(ms.b.bars)) if (ms.idx(ms.base, i) or 0) >= WARMUP), len(ms.b.bars))
    return WARMUP


def _trade(pos: dict, out_date: str, i: int, ret: float, why: str) -> dict:
    """A closed position as one trade: the scale-out pieces sold earlier count in its return and its average exit."""
    sold = pos["sold"]
    px_out = sum(sh * px for sh, px in sold) / (sum(sh for sh, _ in sold) or 1)
    pieces = len(sold) - (0 if why == "scale-out pieces" else 1)
    return {"in": pos["date"], "out": out_date, "ret_pct": round((pos["realized"] + ret) * 100, 2),
            "bars": i - pos["i"], "why": why + (f" (after {pieces} scale-out piece{'s' * (pieces != 1)})"
                                                 if pieces > 0 and why != "scale-out pieces" else ""),
            "px_in": round(pos["px"], 4), "px_out": round(px_out, 4), "i_in": pos["i"], "i_out": i,
            "layers": pos["n"], **({"pieces": pieces} if pieces else {})}


def series_for(data, recipe_or_session, base: str, hours: str = "regular"):
    """The recipes.Multi a strategy is replayed on: the bars its indicators read (view) and, when items trade
    outside regular hours, the sessions its orders may fill in (Multi.hours). A strategy with regular-hours
    indicators then fills on the around-the-clock bars of its timeframe (Multi(fill=...)): it decides when a
    regular bar closes and its price exits (target, trail, stop) watch every bar."""
    sess = recipe_or_session if isinstance(recipe_or_session, str) else (recipe_or_session or {}).get("session")
    v = view(data, sess)
    fill = None
    if hours != "regular" and base != "1d" and isinstance(data, dict) and sess != "24h" and data.get(f"24h:{base}"):
        first = (v.get(base) or [{}])[0].get("date", "")
        fill = [x for x in data[f"24h:{base}"] if x["date"] >= first]   # the same window as its indicators
    ms = recipes.Multi(v, base, fill=fill)
    allowed = {"regular"}
    if hours in ("extended", "24h") and base != "1d":
        allowed.add("extended")
        if hours == "24h" and isinstance(data, dict) and data.get("meta:all_day"):
            allowed.add("overnight")
    ms.hours = allowed if len(allowed) > 1 else None
    return ms


def view(data, recipe_or_session) -> dict:
    """The bars a strategy reads: {tf: bars}. data from data_for() holds both archives (regular under "tf",
    around-the-clock under "24h:tf"); a 24h strategy gets the around-the-clock ones where they exist."""
    if not isinstance(data, dict):
        return {"1d": data}
    sess = recipe_or_session if isinstance(recipe_or_session, str) else (recipe_or_session or {}).get("session")
    reg = {tf: b for tf, b in data.items() if ":" not in tf and isinstance(b, list)}
    if sess != "24h":
        return reg
    return {tf: data.get(f"24h:{tf}") or b for tf, b in reg.items()}


def run(recipe: dict, data, start: int = 0, end: int | None = None, oath: bool = True,
        min_lock_pct: float = 0.5, cost_bps: float = 5.0, series=None, keep_curve: bool = False,
        hours: str = "regular", ext_cost_bps: float = 0.0) -> dict:
    """Replay one recipe. data: {tf: bars} (or a plain daily bar list); series: a prepared recipes.Multi
    (series_for). hours: when orders may fill (regular / extended / 24h); off-hours fills cost ext_cost_bps more."""
    base = recipe.get("tf", "1d")
    if series is None:
        series = series_for(data, recipe, base, hours)
    ms = series
    s = ms.b
    bars = s.bars
    ex = recipe["exit"]
    n = len(bars) if end is None else min(end, len(bars))
    first = max(start, warmup(series))
    k = cost_bps / 10000
    intraday = base != "1d"
    pos, pending_entry, trades, curve, cool = None, False, [], [], 0
    L = ex.get("max_layers", 1)                                  # scaling in (1 = one buy per position)
    SO = ex.get("scale_out_on") or []                            # scaling out: pieces on their own trails
    watch_ext = recipe.get("session") == "24h" and bool(ex["exit_on"] or SO)   # sell rules also watch extended hours
    prev_sig = False
    equity, peak_eq, max_dd, days_in, last_mtm = 1.0, 1.0, 0.0, 0, 1.0
    atrN = s.atr(ex.get("atr_period", 14))                       # atr_stop and the scale-out trails

    def scale_out(i_, h_):
        """At a decision bar: a scale-out rule that holds places a piece of the original position (the rules are
        called every decision bar, so arming is never missed)."""
        if (ms.exit_hit(SO, i_, pos["so_armed"]) and not pos["pending_exit"] and pos["unalloc"] > 1e-9
                and pos["held"] >= ex.get("min_hold_bars", 0)):
            share = min(ex["scale_out_pct"] / 100, pos["unalloc"])
            pos["unalloc"] -= share
            pos["pieces"].append({"share": share, "hh": h_, "atr": atrN[i_] or 0.0})
    rth, judge = s.rth, s.judge
    H = ms.hours                                                 # trading outside regular hours
    kx = k + ext_cost_bps / 10000
    if H:
        ph = s.phases()
        can = [p in H for p in ph]                               # an order can fill at this bar's open
        new = [True] * len(bars)
        if ms.split:                                             # regular-hours indicators: decide when one closes
            new = [i == 0 or ms.idx(base, i) != ms.idx(base, i - 1) for i in range(len(bars))]
        dec = [new[i] and i + 1 < len(bars) and can[i + 1] for i in range(len(bars))]
        kf = [k if p == "regular" else kx for p in ph]
        rth_, judge = can, dec
    else:
        rth_, kf = rth, None
    for i in range(first, n):
        o, h, l, c = s.o[i], s.h[i], s.l[i], s.c[i]
        session_end = intraday and rth[i] and (i == len(bars) - 1 or s.d[i + 1][:10] != s.d[i][:10] or not rth[i + 1])
        ki = kf[i] if kf else k
        if pos is None and pending_entry and rth_[i]:
            pos = {"i": i, "date": s.d[i], "cost": o * (1 + ki), "px": o, "peak": o, "pending_exit": None,
                   "atr": atrN[i - 1] or 0.0, "held": 0, "armed": {}, "n": 1, "frac": 1 / L, "last_px": o, "px0": o,
                   "last_i": i, "left": 1.0, "unalloc": 1.0, "pieces": [], "so_armed": {}, "realized": 0.0,
                   "sold": []}
        elif pos is not None and pending_entry and rth_[i]:      # another layer: equal money, so average costs
            m_ = pos["n"]                                        # are harmonic means
            pos["cost"] = (m_ + 1) / (m_ / pos["cost"] + 1 / (o * (1 + ki)))
            pos["px"] = (m_ + 1) / (m_ / pos["px"] + 1 / o)
            pos.update(n=m_ + 1, frac=(m_ + 1) / L, last_px=o, last_i=i)   # the trail keeps its peak (the user, 2026-12-02)
        pending_entry = False
        if pos is not None and not rth_[i]:                      # outside the trading hours: nothing can fill
            pass
        elif pos is not None:
            floor = pos["px"] * (1 + min_lock_pct / 100) if oath else None
            out, why = None, ""
            for pc in list(pos["pieces"]):                       # scale-out pieces first, each on its own trail
                px_ = None
                if not ex["scale_out_trail_atr"]:                # no trail: the piece sells at this open
                    px_ = o if floor is None or o >= floor else (floor if h >= floor else None)
                else:
                    stop = pc["hh"] - ex["scale_out_trail_atr"] * pc["atr"]
                    if floor is not None:
                        stop = max(stop, floor)
                    if l <= stop:
                        px_ = min(o, stop)
                if px_ is not None:
                    r_ = (px_ * (1 - ki) / pos["cost"] - 1) * pos["frac"] * pc["share"]
                    equity *= 1 + r_
                    pos["realized"] += r_
                    pos["left"] -= pc["share"]
                    pos["sold"].append((pc["share"], px_))
                    pos["pieces"].remove(pc)
                else:
                    pc["hh"] = max(pc["hh"], h)
            if pos["left"] <= 1e-9:                              # every piece sold: the trade is done
                trades.append(_trade(pos, s.d[i], i, 0.0, "scale-out pieces"))
                pos = None
                cool = ex.get("cooldown_bars", 0)
        if pos is not None and rth_[i]:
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
                    if (pos["peak"] / pos["px0"] - 1) * 100 >= pp["act_atr"] * a_ / s.c[i - 1] * 100:
                        k_ = {"strong_up": pp["k_strong"], "up": pp["k_up"], "weakening": pp["k_weak"],
                              "down": pp["k_down"]}.get(s.trend(i - 1), pp["k_up"])
                        t_ = pos["peak"] - k_ * a_
                        stops.append(max(t_, floor) if floor is not None else t_)
                # trails switch on from the FIRST buy's price: a dip buy lowers the average cost, but it neither
                # restarts a running trail nor switches on one that was not running (the user, 2026-12-02)
                if ex["trail_pct"] and pos["peak"] >= pos["px0"] * (1 + ex["trail_after_pct"] / 100):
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
                ret = (out * (1 - ki) / pos["cost"] - 1) * pos["frac"] * pos["left"]
                equity *= 1 + ret
                pos["sold"].append((pos["left"], out))
                trades.append(_trade(pos, s.d[i], i, ret, why))
                pos = None
                cool = ex.get("cooldown_bars", 0)
            else:
                pos["peak"] = max(pos["peak"], h)
        if pos is not None and judge[i]:                         # decisions at bars that end in regular hours
            pos["held"] += 1
            held = pos["held"]
            hit = bool(ex["exit_on"]) and ms.exit_hit(ex["exit_on"], i, pos["armed"])   # arming never skips a bar
            if not pos["pending_exit"] and held >= ex.get("min_hold_bars", 0):
                if ex["time_stop_bars"] and held >= ex["time_stop_bars"] and not (
                        ex.get("protect_uptrend") and s.trend(i) in ("up", "strong_up")):
                    pos["pending_exit"] = "time stop"
                elif hit:
                    pos["pending_exit"] = "exit signal"
            if SO:                                               # scaling out: a piece of the original position
                scale_out(i, h)
        elif pos is not None and watch_ext:                      # pre-market, after-hours, overnight: the sell rules
            hit = ms.exit_hit(ex["exit_on"], i, pos["armed"])    # (and arming) still watch; a sell waits for the open
            if hit and not pos["pending_exit"] and pos["held"] >= ex.get("min_hold_bars", 0):
                pos["pending_exit"] = "exit signal (outside regular hours)"
            if SO:                                               # and the scale-out rules: a piece's trail
                scale_out(i, h)                                  # fills once orders can
        if pos is None and judge[i] and cool:                    # cooldown after a sell
            cool -= 1
        elif pos is None and i < n - 1 and judge[i] and ms.entry(recipe, i):
            pending_entry = True
        elif L > 1 and judge[i]:                                 # scaling in: a fresh signal adds a layer
            sig = pos is not None and ms.entry(recipe, i)
            if (sig and not prev_sig and pos["n"] < L and i < n - 1 and not pos["pending_exit"]
                    and i - pos["last_i"] >= ex.get("layer_gap_bars", 0)
                    and c <= pos["last_px"] * (1 - ex.get("add_below_pct", 0) / 100)):
                pending_entry = True
        if L > 1 and judge[i]:
            prev_sig = ms.entry(recipe, i)
        mtm = equity * (1 + (c * (1 - k) / pos["cost"] - 1) * pos["frac"] * pos["left"]) if pos else equity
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
        open_ = {"in": pos["date"], "bars": n - 1 - pos["i"], "px_in": pos["px"],
                 "unrealized_pct": round((s.c[n - 1] * (1 - k) / pos["cost"] - 1) * pos["frac"] * pos["left"] * 100, 2),
                 **({"realized_pct": round(pos["realized"] * 100, 2)} if pos["sold"] else {}),
                 "layers": pos["n"]}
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


def dollars(m: dict, budget: float, layers: int = 1) -> dict:
    """What the replay would really have made in dollars, traded as an item trades it: each buy (layer) is
    budget / layers in WHOLE shares at the entry price (a buy too small for one share doesn't happen), each trade's
    return after costs, and a trade still open at the end counted at the last price (a loss the Oath holds is real)."""
    L = max(1, int(layers or 1))
    closed, bought = 0.0, 0
    for t in m.get("trade_list") or []:
        px = float(t.get("px_in") or 0)
        q = math.floor(budget / L / px) * int(t.get("layers") or 1) if px > 0 else 0
        bought += q > 0
        closed += q * px * t["ret_pct"] / 100
    o = m.get("open") or {}
    px = float(o.get("px_in") or 0)
    q = math.floor(budget / L / px) * int(o.get("layers") or 1) if px > 0 else 0
    held = q * px * (o.get("unrealized_pct", 0.0) + o.get("realized_pct", 0.0)) / 100
    return {"dollars": round(closed + held, 2), "closed": round(closed, 2), "open": round(held, 2),
            "budget": round(budget, 2), "trades": bought, "open_shares": q}


def evaluate(recipe: dict, data, st: dict | None = None, series=None, since: str | None = None,
             min_bars: int = 40, budget: float | None = None) -> dict | None:
    """Full, in-sample and out-of-sample results on one ticker (None if too little data).
    data: {tf: bars} or a daily bar list. since: only judge bars from this date (same window as a rival).
    budget: also replay the full window in dollars at this buy size (full["real"], see dollars())."""
    st = st or settings()
    ms = series or series_for(data, recipe, recipe.get("tf", "1d"), hours_of(recipe, st))
    n = len(ms.b.bars)
    lo = max(warmup(ms), start_index(ms, since))
    if n - lo < min_bars:
        return None
    split = lo + int((n - lo) * (1 - OOS_FRACTION))
    kw = dict(oath=st["oath"], min_lock_pct=st["min_lock_pct"], cost_bps=st["cost_bps"], series=ms,
              ext_cost_bps=st.get("ext_cost_bps", 0.0))
    full = run(recipe, None, start=lo, **kw)
    ins = run(recipe, None, start=lo, end=split, **kw)
    oos = run(recipe, None, start=split, **kw)
    for m in (ins, oos):
        m.pop("trade_list", None)
    for m in (full, ins, oos):
        m["score"] = score(m)
    if budget:
        full["real"] = dollars(full, budget, recipe.get("exit", {}).get("max_layers", 1))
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
    """{tf: bars} from the archive for one ticker (fetched from Robinhood first if it was never collected)."""
    from dreadfox import bars as archive
    archive.ensure(sym)
    out = {tf: b for tf in (tfs or archive.ORDER) if (b := archive.load(sym, tf))}
    for tf in tfs or archive.ORDER:                     # the around-the-clock bars, for strategies that read them
        if tf != "1d" and (e := archive.load(sym, tf, ext=True)) and e[-1].get("rth") is not None:
            out[f"24h:{tf}"] = e
    out["meta:all_day"] = archive.all_day(sym)          # trades in Robinhood's overnight 24 Hour Market
    return out


def bars(symbols: list, max_age_h: float = 18, rh=None) -> dict:
    """{SYM: daily bars} from the archive (collected first if a ticker has none yet)."""
    from dreadfox import bars as archive
    missing = [x for x in symbols if not archive.load(x, "1d")]
    if missing:
        try:
            archive.collect(missing, mark=False)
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
