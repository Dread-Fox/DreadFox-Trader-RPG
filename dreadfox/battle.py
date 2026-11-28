"""Order book -> battlefield: bulls (bids) vs bears (asks).

Each price level is a regiment. A level counts as REAL troops only if its size is
at least `ignore_levels_below_pct_of_largest`% of the largest level within the
battle window (the user's anti-spoofing rule); smaller levels are phantoms
(1-share ladders and the like) and are drawn as ghosts that add no power.
"""
from datetime import datetime, timezone


def _px(level) -> float:
    p = level.get("price")
    return float(p["amount"] if isinstance(p, dict) else p)


def _qty(level) -> float:
    return float(level.get("quantity", 0))


def battle_from_book(symbol: str, book: dict, quote: dict | None, cfg: dict,
                     depth_pct: float = 3.0, max_levels: int = 12) -> dict:
    ob = cfg.get("orderbook", {})
    min_pct = float(ob.get("ignore_levels_below_pct_of_largest", 5.0))
    bids = sorted(((_px(l), _qty(l)) for l in book.get("bids") or []), key=lambda x: -x[0])
    asks = sorted(((_px(l), _qty(l)) for l in book.get("asks") or []), key=lambda x: x[0])
    q = quote or {}
    last = float(q.get("last_extended_hours_trade_price") or q.get("last_trade_price") or 0) or None
    if not bids or not asks:
        return {"symbol": symbol, "status": "empty", "last": last, "bulls": [], "bears": [],
                "reason": "no resting orders (market closed or no book)"}
    best_bid, best_ask = bids[0][0], asks[0][0]
    mid = (best_bid + best_ask) / 2
    lo, hi = mid * (1 - depth_pct / 100), mid * (1 + depth_pct / 100)
    b_win = [x for x in bids if x[0] >= lo]
    a_win = [x for x in asks if x[0] <= hi]
    largest = max([x[1] for x in b_win + a_win] or [1])
    cut = largest * min_pct / 100

    def regiments(levels):
        """Every real level is its own regiment; each run of consecutive phantom levels is merged
        into one ghost squad, so ladders can never crowd real troops out of view."""
        out, ghosts = [], []

        def flush():
            if ghosts:
                out.append({"price": round(ghosts[0][0], 4), "price_to": round(ghosts[-1][0], 4),
                            "qty": sum(g[1] for g in ghosts), "real": False, "levels": len(ghosts),
                            "dist_pct": round(abs(ghosts[0][0] - mid) / mid * 100, 3)})
                ghosts.clear()
        for p, q_ in levels:
            if q_ >= cut:
                flush()
                out.append({"price": round(p, 4), "qty": q_, "real": True, "levels": 1,
                            "dist_pct": round(abs(p - mid) / mid * 100, 3)})
            else:
                ghosts.append((p, q_))
        flush()
        return out[:max_levels]

    bulls, bears = regiments(b_win), regiments(a_win)
    bull_power = sum(r["qty"] * r["price"] for r in bulls if r["real"])
    bear_power = sum(r["qty"] * r["price"] for r in bears if r["real"])
    total = bull_power + bear_power
    share = bull_power / total if total else 0.5
    verdict = ("Bulls hold the field" if share >= 0.6 else "Bears press the attack" if share <= 0.4
               else "Stalemate on the field")
    real_bid = next((r for r in bulls if r["real"]), None)
    real_ask = next((r for r in bears if r["real"]), None)
    return {
        "symbol": symbol, "status": "ok",
        "ts": book.get("updated_at") or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "last": last, "best_bid": best_bid, "best_ask": best_ask, "mid": round(mid, 4),
        "spread_pct": round((best_ask - best_bid) / mid * 100, 3),
        "real_bid": real_bid and real_bid["price"], "real_ask": real_ask and real_ask["price"],
        "real_mid": round((real_bid["price"] + real_ask["price"]) / 2, 4) if real_bid and real_ask else None,
        "bulls": bulls, "bears": bears, "phantom_cut": round(cut, 2),
        "bull_power": round(bull_power, 2), "bear_power": round(bear_power, 2),
        "bull_share": round(share, 3), "verdict": verdict, "depth_pct": depth_pct,
    }


# Demo books shaped like real snapshots seen on 2026-11-25 (used when the market is closed)
DEMO = {
    "AGQ": {"updated_at": "demo", "bids": [
        {"price": "29.45", "quantity": 11}, *[{"price": f"{29.42 - i * 0.01:.2f}", "quantity": 1} for i in range(13)],
        {"price": "29.10", "quantity": 100}, {"price": "28.95", "quantity": 60}],
        "asks": [{"price": "30.00", "quantity": 200}, *[{"price": f"{30.03 + i * 0.01:.2f}", "quantity": 1}
                                                       for i in range(15)],
                 {"price": "30.40", "quantity": 28}, {"price": "30.60", "quantity": 100}]},
    "LHX": {"updated_at": "demo", "bids": [
        {"price": "259.00", "quantity": 26}, {"price": "258.02", "quantity": 8}, {"price": "256.78", "quantity": 7},
        {"price": "255.10", "quantity": 1}, {"price": "254.00", "quantity": 15}],
        "asks": [{"price": "265.00", "quantity": 1}, {"price": "263.40", "quantity": 5},
                 {"price": "262.80", "quantity": 20}, {"price": "266.20", "quantity": 13},
                 {"price": "267.40", "quantity": 10}]},
}
DEMO_QUOTES = {"AGQ": {"last_trade_price": "29.76"}, "LHX": {"last_trade_price": "261.89"}}
