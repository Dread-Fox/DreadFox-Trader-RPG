"""Sector scanner: ticker signals, sector states, War Council funding."""
from dreadfox import game, scanner, signals

C = game.cfg()


def bars_from(closes, rng=1.0, vols=None):
    vols = vols or [1_000_000] * len(closes)
    return [{"date": f"d{i:03d}", "open": c, "high": c + rng / 2, "low": c - rng / 2, "close": c, "volume": v}
            for i, (c, v) in enumerate(zip(closes, vols))]


FLAT = bars_from([100.0] * 120)


def test_breakout_on_volume_in_uptrend():
    closes = [100 + i * 0.5 for i in range(119)] + [100 + 118 * 0.5 + 3]
    vols = [1_000_000] * 119 + [3_000_000]
    r = scanner.ticker_scan(bars_from(closes, vols=vols), FLAT, C)
    assert "breakout" in [x["type"] for x in r["setups"]] and r["rs20"] > 0 and r["vol_ratio"] == 3.0


def test_trend_pullback_to_ema20():
    closes = [100 + i * 0.5 for i in range(115)]
    top = closes[-1]
    closes += [top - 1.5, top - 3, top - 4, top - 4.5, top - 3.5]     # pull back to the EMA20, bounce
    b = bars_from(closes, rng=4.0)                                    # realistic daily range (ATR ~4)
    r = scanner.ticker_scan(b, FLAT, C)
    assert r["trend"] in ("up", "strong_up")
    assert "trend_pullback" in [x["type"] for x in r["setups"]]


def test_reversal_after_selloff_finding_support():
    closes = [200 - i * 0.9 for i in range(100)]                      # long slide (oversold)
    closes += [110, 109, 108.5, 109.5, 111, 112.5, 114, 116, 118, 120]   # higher lows, turning up
    b = bars_from(closes, rng=1.0)
    r = scanner.ticker_scan(b, FLAT, C)
    assert r["sold_off"]
    assert "reversal" in [x["type"] for x in r["setups"]]


def _row(sector, trend, rs20, rs60, setups=(), sold=False, lev=False):
    return {"sector": sector, "trend": trend, "rs20": rs20, "rs60": rs60, "setups": [{"type": t} for t in setups],
            "sold_off": sold, "leveraged": lev, "inverse": False, "lev": 2.0 if lev else 1.0}


def test_sector_states_and_delevered_scoring():
    rows = {"A1": _row("Alpha", "strong_up", 8, 12), "A2": _row("Alpha", "up", 6, 10),
            "B1": _row("Beta", "down", -10, -30, ["reversal"], True), "B2": _row("Beta", "down", -12, -28, [], True),
            "O1": _row("Oil", "up", 10, 20, lev=True)}
    s = scanner.sector_scan(rows, C)
    assert list(s)[0] == "Alpha" and s["Alpha"]["state"] == "leading"
    assert s["Beta"]["state"] == "finding_support"
    assert s["Oil"]["delevered"] and s["Oil"]["rs20"] == 5.0                     # 10 / 2x


def test_council_funds_leaders_and_support_floor():
    sectors = {"Alpha": {"score": 10, "state": "leading", "rank": 1}, "Gamma": {"score": 5, "state": "strong", "rank": 2},
               "Beta": {"score": -20, "state": "finding_support", "rank": 3},
               "Delta": {"score": -15, "state": "weak", "rank": 4}}
    w = signals.council_from_scanner(sectors, {}, 0.10)
    assert w["Beta"]["weight"] == 0.10 and w["Delta"]["weight"] == 0
    assert abs(w["Alpha"]["weight"] - 0.6) < 1e-6 and abs(w["Gamma"]["weight"] - 0.3) < 1e-6
    assert abs(sum(r["weight"] for r in w.values()) - 1.0) < 1e-6


def _climb(n=120):
    closes, x = [], 100.0
    for i in range(n):                                   # up 1.2, down 0.5: a steady uptrend that isn't stretched
        x += 1.2 if i % 2 == 0 else -0.5
        closes.append(x)
    return closes


def test_a_strong_trend_is_a_setup_without_any_dip():
    r = scanner.ticker_scan(bars_from(_climb(), rng=1.5), FLAT, C)
    types = [x["type"] for x in r["setups"]]
    assert "strong_trend" in types and "dip_bounce" not in types
    assert r["rs20"] > 0 and r["rsi"] <= 75


def test_strong_trend_respects_its_settings():
    b = bars_from(_climb(), rng=1.5)
    off = {**C, "scanner": {**C["scanner"], "strong_trend": {"enabled": False}}}
    assert "strong_trend" not in [x["type"] for x in scanner.ticker_scan(b, FLAT, off)["setups"]]
    hot = {**C, "scanner": {**C["scanner"], "strong_trend": {"max_rsi": 40}}}      # stretched: not a buy
    assert "strong_trend" not in [x["type"] for x in scanner.ticker_scan(b, FLAT, hot)["setups"]]
    lag = {**C, "scanner": {**C["scanner"], "strong_trend": {"min_rs20": 1000}}}   # not beating the benchmark
    assert "strong_trend" not in [x["type"] for x in scanner.ticker_scan(b, FLAT, lag)["setups"]]


def test_a_downtrend_is_never_a_strong_trend():
    r = scanner.ticker_scan(bars_from([300 - x for x in _climb()], rng=1.5), FLAT, C)
    assert "strong_trend" not in [x["type"] for x in r["setups"]]
