"""Tests for the Iron Purse ratchet, War Council weights, slots/encumbrance and auto-classification."""
from datetime import datetime
from zoneinfo import ZoneInfo

from dreadfox import classify, game, ratchet, signals

C = game.cfg()
IP = {**C["iron_purse"], "enabled": True, "auto_ratchet": True}
S = C["strategy"]


# ---------- Oath of the Iron Purse ----------

def test_no_stop_before_activation():
    assert signals.ratchet_stop(100, 102.9, IP)["stop"] is None


def test_ratchet_ladder_locks_growing_share():
    assert signals.ratchet_stop(100, 103, IP)["stop"] == 101.5      # 50% of +3
    assert signals.ratchet_stop(100, 106, IP)["stop"] == 103.6      # 60% of +6
    assert signals.ratchet_stop(100, 110, IP)["stop"] == 107.5      # 75% of +10
    assert signals.ratchet_stop(100, 116, IP)["stop"] == 112.0      # stays 75% above +10


def test_ratchet_stop_never_below_cost():
    for peak in (103, 104, 108, 125, 200):
        assert signals.ratchet_stop(100, peak, IP)["stop"] > 100


def test_needs_raise_only_up_and_meaningfully():
    tgt = signals.ratchet_stop(100, 106, IP)                         # 103.6
    assert signals.needs_raise(None, tgt, 100, 105, IP)
    assert not signals.needs_raise(103.4, tgt, 100, 105, IP)         # < 0.5% of cost higher
    assert signals.needs_raise(103.0, tgt, 100, 105, IP)
    assert not signals.needs_raise(104.0, tgt, 100, 105, IP)         # would lower it
    assert not signals.needs_raise(None, tgt, 100, 103.5, IP)        # target above price


def test_manage_time_stop_waived_at_a_loss():
    bars = [{"high": 101} for _ in range(12)]
    m = signals.manage({"entry": 100, "stop": None}, bars, 99, S, IP)
    assert m["action"] == "hold" and "waived" in m["reason"]
    m = signals.manage({"entry": 100, "stop": None}, bars, 100.5, S, IP)
    assert m["action"] == "exit_time_stop"


def test_manage_no_trailing_switch_under_oath():
    m = signals.manage({"entry": 100, "stop": None}, [{"high": 107}], 106.5, S, IP)
    assert m["action"] != "switch_to_trailing" and m["ratchet"]["active"]
    m = signals.manage({"entry": 100, "stop": 97}, [{"high": 107}], 106.5, S, None)   # Blood Price
    assert m["action"] == "switch_to_trailing"


def test_ratchet_peaks_reset_on_new_cost_basis_and_wanted():
    st = ratchet.update_peaks({}, {"MU": {"qty": 14, "avg_cost": 100.0}}, {"MU": {"price": 104.0}})
    st = ratchet.update_peaks(st, {"MU": {"qty": 14, "avg_cost": 100.0}}, {"MU": {"price": 102.0}})
    assert st["MU"]["peak"] == 104.0
    w = ratchet.wanted(st, {"MU": {"qty": 14.5, "avg_cost": 100}}, {"MU": {"price": 102.5}}, {}, IP)
    assert w and w[0]["qty"] == 14 and w[0]["new_stop"] == round(100 * (1 + 4 * signals.lock_fraction(4, IP["lock_ladder"]) / 100), 2)
    st = ratchet.update_peaks(st, {"MU": {"qty": 20, "avg_cost": 110.0}}, {"MU": {"price": 109.0}})
    assert st["MU"] == {"cost": 110.0, "peak": 110.0}               # bought more: peak restarts
    assert ratchet.update_peaks(st, {}, {}) == {}                    # sold: forgotten


def test_ratchet_skips_fractional_only_positions():
    st = {"SCHD": {"cost": 35.0, "peak": 37.0}}
    assert ratchet.wanted(st, {"SCHD": {"qty": 0.56}}, {"SCHD": {"price": 36.5}}, {}, IP) == []


def test_market_hours():
    et = ZoneInfo("America/New_York")
    assert ratchet.market_open(datetime(2026, 11, 30, 10, 0, tzinfo=et))
    assert not ratchet.market_open(datetime(2026, 11, 30, 17, 0, tzinfo=et))
    assert not ratchet.market_open(datetime(2026, 11, 28, 10, 0, tzinfo=et))   # Saturday


# ---------- War Council ----------

def _bars(start, end, n=20):
    return [{"close": start + (end - start) * i / (n - 1)} for i in range(n)]


def test_council_weights_follow_strength():
    st = {"Technology": [signals.sector_strength(_bars(100, 110), 112)],
          "Defense": [signals.sector_strength(_bars(100, 103), 104)],
          "Income": [signals.sector_strength(_bars(100, 95), 94)]}
    w = signals.council_weights(st)
    assert w["Technology"]["weight"] > w["Defense"]["weight"] > 0
    assert w["Income"]["weight"] == 0
    assert abs(sum(r["weight"] for r in w.values()) - 1) < 1e-3


def test_council_tilt_shifts_weight():
    st = {"A": [signals.sector_strength(_bars(100, 105), 106)],
          "B": [signals.sector_strength(_bars(100, 105), 106)]}
    w = signals.council_weights(st, {"A": 1.5})
    assert w["A"]["weight"] > w["B"]["weight"]


def test_all_sectors_falling_means_no_weight():
    st = {"A": [signals.sector_strength(_bars(100, 90), 89)]}
    assert signals.council_weights(st)["A"]["weight"] == 0


# ---------- slots / encumbrance ----------

def test_slot_usage_and_encumbrance():
    u = game.slot_usage(["MU", "SPCX", "NVDA", "GD"], 1, C)          # 4 blades, 8 weapon slots at L1
    assert u["weapon"]["used"] == 4 and u["weapon"]["cap"] == 8
    assert not u["weapon"]["encumbered"] and not u["weapon"]["full"]
    nine = ["MU", "SPCX", "NVDA", "GD", "LHX", "NOC", "KTOS", "AVAV", "CCJ"]
    u = game.slot_usage(nine, 1, C)
    assert u["weapon"]["encumbered"] and u["weapon"]["full"]
    u = game.slot_usage(["SCHD", "JEPI", "DIVO"], 1, C)
    assert u["armor"]["full"] and not u["armor"]["encumbered"]


def test_weight_limits_make_a_slot_overweight():
    acct = {"cash": -6000.0, "positions": [{"symbol": "MU", "qty": 7, "price": 676.0, "avg_cost": 641.4},
                                           {"symbol": "NVDA", "qty": 27, "price": 151.0, "avg_cost": 150.3},
                                           {"symbol": "SPCX", "qty": 13, "price": 133.7, "avg_cost": 132.6}]}
    u = game.slot_usage(["MU", "NVDA", "SPCX"], 1, C, acct)["weapon"]
    eq = -6000 + 7 * 676 + 27 * 151 + 13 * 133.7
    ceil = C["exposure"]["max_total_invested_pct"] / 100                # the user's current exposure ceiling
    item = C["slots"]["weapon"]["max_item_pct_of_ceiling"] / 100
    assert abs(u["item_cap"] - eq * ceil * item) < 0.02 and abs(u["total_cap"] - eq * ceil) < 0.02
    assert u["heavy"] == sorted(k for k, v in u["values"].items() if v > u["item_cap"])
    assert u["encumbered"] == bool(u["heavy"] or u["overweight"])


def test_weight_trims_take_only_the_excess():
    from dreadfox.raid import weight_trims
    t = weight_trims({"weapon": {"item_cap": 3291, "total_cap": 9403, "weight": 10682,
                                 "values": {"MU": 4750, "NVDA": 4077, "SPCX": 1740, "WPM": 133}}})
    assert t == {"MU": 1459, "NVDA": 786}                              # item limits already fix the total
    t = weight_trims({"weapon": {"item_cap": 5000, "total_cap": 8000, "weight": 10000,
                                 "values": {"A": 4000, "B": 3500, "C": 2500}}})
    assert t == {"A": 2000}                                           # the heaviest first


def test_asset_info_elements():
    assert game.asset_info("MU", C)["element"] == "Lightning"
    assert game.asset_info("GD", C)["element"] == "Steel"
    assert game.asset_info("TQQQ", C)["slot"] == "gauntlets"
    assert game.asset_info("SQQQ", C)["slot"] == "helmet"


# ---------- auto-classification ----------

def F(sector, industry, desc, dy=None):
    return {"sector": sector, "industry": industry, "description": desc, "dividend_yield": dy}


FUND = ("Miscellaneous", "Investment Trusts Or Mutual Funds")


def test_classify_stocks_by_industry():
    k = classify.classify("XYZ", F("Electronic Technology", "Semiconductors", "Makes chips.", "0.3"), C)
    assert (k["sector"], k["item_type"], k["element"]) == ("Technology", "stock", "Lightning")
    k = classify.classify("XYZ", F("Electronic Technology", "Aerospace & Defense", "Builds jets.", "1.7"), C)
    assert k["sector"] == "Defense"
    k = classify.classify("XYZ", F("Non-Energy Minerals", "Precious Metals", "Gold miner.", "5.8"), C)
    assert (k["sector"], k["item_type"]) == ("Gold & Silver Miners", "dividend_stock")
    k = classify.classify("XYZ", F("Non-Energy Minerals", "Other Metals/Minerals", "Provides uranium.", "0.2"), C)
    assert k["sector"] == "Nuclear"


def test_classify_funds_by_description():
    k = classify.classify("X", F(*FUND, "X provides 3x leveraged exposure to the NASDAQ-100."), C)
    assert (k["sector"], k["item_type"]) == ("Technology", "leveraged")
    k = classify.classify("X", F(*FUND, "X provides (-3x) inverse exposure to the NASDAQ-100."), C)
    assert k["item_type"] == "hedge"
    k = classify.classify("X", F(*FUND, "X provides -2x the daily performance of silver."), C)
    assert (k["sector"], k["item_type"]) == ("Metals - Silver", "hedge")
    k = classify.classify("X", F(*FUND, "X tracks the silver spot price."), C)
    assert (k["sector"], k["item_type"]) == ("Metals - Silver", "fund")
    k = classify.classify("X", F(*FUND, "X invests in large-cap stocks. It seeks monthly income.", "7"), C)
    assert (k["sector"], k["item_type"]) == ("Income", "income_etf")
    k = classify.classify("X", F(*FUND, "X tracks an index of US Treasury bonds."), C)
    assert (k["sector"], k["item_type"]) == ("Bonds", "bond_etf")


def test_user_sector_wins_and_unknown_is_flagged():
    k = classify.classify("SPCX", F("Communications", "Specialty Telecommunications", "Rockets."), C, "Technology")
    assert k["sector"] == "Technology" and k["source"] == "universe.csv"
    k = classify.classify("ODD", F("Miscellaneous", "Something Odd", "An unusual thing."), C)
    assert k["sector"] == "Unclassified" and not k["confident"]


# ---------- ATR trailing stops ----------
from datetime import date
from dreadfox import dividends

A = C["atr"]


def _ohlc(n, close=100.0, rng=4.0):
    return [{"high": close + rng / 2, "low": close - rng / 2, "close": close} for _ in range(n)]


def test_atr_pct():
    assert signals.atr_pct(_ohlc(10)) is None                     # needs period + 1 bars
    assert signals.atr_pct(_ohlc(20, 100, 4)) == 4.0              # constant 4-point range on 100


def test_trail_is_two_atr_clamped():
    assert signals.trail_pct(3.5, 120, 100, A)["trail_pct"] == 7.0
    assert signals.trail_pct(0.1, 120, 100, A)["trail_pct"] == A["min_trail_pct"]
    assert signals.trail_pct(20, 120, 100, A)["trail_pct"] == A["max_trail_pct"]


def test_oath_narrows_trail_so_fill_stays_above_cost():
    t = signals.trail_pct(3.5, 103, 100, A, IP)
    assert t["trail_pct"] < 7.0
    assert 103 * (1 - t["trail_pct"] / 100) >= 100 * (1 + IP["min_lock_pct"] / 100) - 0.01
    assert signals.trail_pct(3.5, 100.6, 100, A, IP)["trail_pct"] is None     # no room yet: wait


def test_ratchet_leaves_trailing_shares_alone():
    st = {"MU": {"cost": 100.0, "peak": 110.0}}
    w = ratchet.wanted(st, {"MU": {"qty": 14}}, {"MU": {"price": 109.0}}, {}, IP, {"MU": 5})
    assert w[0]["qty"] == 9
    assert ratchet.wanted(st, {"MU": {"qty": 14}}, {"MU": {"price": 109.0}}, {}, IP, {"MU": 14}) == []


# ---------- Tide Harvest ----------

def test_next_ex_date_listed_or_estimated():
    today = date(2026, 11, 27)
    assert dividends.next_ex_date("2026-12-09", "Quarterly", today) == {"ex_date": "2026-12-09", "estimated": False}
    nx = dividends.next_ex_date("2026-11-24", "Monthly", today)      # 4th Tuesday -> 4th Tuesday
    assert nx["ex_date"] == "2026-12-22" and nx["estimated"]
    assert dividends.next_ex_date("2026-09-10", "Quarterly", today)["ex_date"] == "2026-12-10"
    assert dividends.next_ex_date("2026-11-27", "Monthly", today)["ex_date"] == "2026-11-27"   # today
    assert dividends.next_ex_date(None, "Monthly", today)["ex_date"] is None


def test_estimate_copies_the_same_month_a_year_earlier():
    hist = ["2025-12-10", "2026-03-25", "2026-06-24", "2026-09-23"]     # SCHD: 4th Wed, 2nd Wed in December
    nx = dividends.next_ex_date("2026-12-09", "Quarterly", date(2026, 12, 10), hist)
    assert nx["ex_date"] == "2027-03-24" and nx["estimated"] and "Mar 25, 2026" in nx["basis"]
    nx = dividends.next_ex_date("2026-12-09", "Quarterly", date(2026, 12, 10))  # no history: weekday pattern
    assert nx["ex_date"] == "2027-03-10" and "last ex-date" in nx["basis"]
    assert dividends.next_ex_date("2026-09-23", "Quarterly", date(2026, 12, 1), ["2026-12-09"]) == \
        {"ex_date": "2026-12-09", "estimated": False}                    # a declared date ahead wins
    assert dividends.next_ex_date("2026-09-23", None, date(2026, 12, 1), ["2026-03-25", "2026-06-24"])["estimated"]


def test_frequency_override_and_inference():
    f = {"distribution_frequency": "Quarterly"}
    assert dividends.frequency("SCHD", f, {"assets": {"SCHD": {"dividend_frequency": "Monthly"}}}) == "Monthly"
    assert dividends.frequency("SCHD", f, {"assets": {"SCHD": {}}}) == "Quarterly"
    assert dividends.frequency("X", {}, None, ["2026-01-05", "2026-02-04", "2026-03-04"]) == "Monthly"


def test_estimated_ex_date_never_opens_the_buy_window():
    fri = date(2026, 11, 27)
    w = dividends.window("2026-12-01", fri, 3, estimated=True)
    assert not w["in_window"] and w["awaiting_declaration"]
    assert "not declared" in dividends.date_status({"ex_date": "2026-12-01", "estimated": True, "basis": "x"})


def test_refresh_keeps_history_and_uses_the_declared_amount(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(dividends, "CAL", tmp_path / "dividends.json")
    monkeypatch.setattr(dividends.game, "STATE", tmp_path)
    (tmp_path / "dividends.json").write_text(json.dumps({"ts": "x", "funds": {}, "history": {"SCHD": ["2026-09-23"]}}))

    class RH:
        def get_fundamentals(self, syms):
            return [{"symbol": "SCHD", "ex_dividend_date": "2026-12-09", "dividend_per_share": "0.2665",
                     "distribution_frequency": "Quarterly"}]
        def get_dividends(self):
            return [{"instrument": "u1", "ex_dividend_date": "2026-12-09", "rate": "0.2798", "state": "pending"},
                    {"instrument": "u1", "ex_dividend_date": "2026-03-25", "rate": "0.25", "state": "paid"}]
        def get_symbol_by_url(self, url):
            return "SCHD"
    cal = dividends.refresh(["SCHD"], RH())
    assert cal["history"]["SCHD"] == ["2026-03-25", "2026-09-23", "2026-12-09"]
    assert cal["funds"]["SCHD"]["dividend_per_share"] == "0.2798"
    nx = dividends.lookup(cal, "SCHD", date(2026, 12, 10))
    assert nx["ex_date"] == "2027-03-24" and nx["estimated"]


def test_buy_window_is_last_trading_days_before_ex():
    fri = date(2026, 11, 27)
    w = dividends.window("2026-12-01", fri, 3)                    # Tue: Mon + Tue = 2 trading days
    assert w["in_window"] and w["days_to_ex"] == 2
    assert not dividends.window("2026-12-09", fri, 3)["in_window"]   # 8 trading days away
    assert not dividends.window("2026-11-27", fri, 3)["in_window"]   # ex-date today: too late
    assert dividends.window("2026-11-30", fri, 3)["days_to_ex"] == 1  # Monday ex: today is the last day


def test_harvest_review_holds_in_window_and_exits_after():
    acct = {"cash": 0, "positions": [
        {"symbol": "JEPI", "qty": 5.3, "avg_cost": 50.0, "price": 55.0},
        {"symbol": "DIVO", "qty": 10, "avg_cost": 50.0, "price": 55.0},
        {"symbol": "SCHD", "qty": 10, "avg_cost": 50.0, "price": 49.0}]}
    from dreadfox import raid
    cal = {"JEPI": {"ex_date": "2026-12-01", "in_window": True, "days_to_ex": 2},
           "DIVO": {"ex_date": "2026-12-24", "in_window": False, "days_to_ex": 19},
           "SCHD": {"ex_date": "2026-12-09", "in_window": False, "days_to_ex": 8}}
    rows = {r["symbol"]: r for r in raid.holdings_review(C, acct, {}, {"JEPI": 1.0, "DIVO": 1.0, "SCHD": 1.0}, cal)}
    assert rows["JEPI"]["council"].startswith("harvest_hold")
    assert rows["DIVO"]["council"].startswith("harvest_exit") and rows["DIVO"]["sell_qty"] == 10
    assert rows["SCHD"]["council"].startswith("harvest_wait")       # below cost: strict Oath


# ---------- the Warden's record ----------

def _b(h, l, c):
    return {"high": h, "low": l, "close": c}


def test_judge_veto_goal_first_means_veto_wrong():
    bars = [_b(101, 99, 100), _b(106.5, 100, 106)]
    assert signals.judge_veto(100, bars, S, 10)["verdict"] == "wrong"


def test_judge_veto_stop_first_means_veto_right():
    bars = [_b(101, 96.5, 97)]
    assert signals.judge_veto(100, bars, S, 10)["verdict"] == "right"


def test_judge_veto_same_bar_both_is_neutral_and_pending_until_horizon():
    assert signals.judge_veto(100, [_b(107, 96, 100)], S, 10)["verdict"] == "neutral"
    assert signals.judge_veto(100, [_b(101, 99.5, 100)] * 3, S, 10)["verdict"] == "pending"


def test_judge_veto_after_horizon_uses_close():
    flat = [_b(101, 99.5, 100)] * 9
    assert signals.judge_veto(100, flat + [_b(102, 100, 101.5)], S, 10)["verdict"] == "wrong"
    assert signals.judge_veto(100, flat + [_b(100, 98.5, 98.8)], S, 10)["verdict"] == "right"
    assert signals.judge_veto(100, flat + [_b(100.5, 99.5, 100.2)], S, 10)["verdict"] == "neutral"


def test_warden_levels():
    w = C["warden"]
    assert signals.warden_level(0, w) == {"level": 1, "title": "Night Watch"}
    assert signals.warden_level(25, w)["title"] == "Keeper of the Ledger"
    assert signals.warden_level(999, w)["title"] == "Elder Warden"


def test_warden_xp_from_journal():
    ev = [{"ts": "1", "event": "veto", "veto_id": "V-1", "symbol": "GD"},
          {"ts": "2", "event": "veto", "veto_id": "V-2", "symbol": "LHX"},
          {"ts": "3", "event": "veto", "veto_id": "V-3", "symbol": "NOC"},
          {"ts": "4", "event": "veto_judged", "veto_id": "V-1", "verdict": "right"},
          {"ts": "5", "event": "veto_judged", "veto_id": "V-2", "verdict": "wrong"}]
    w = game.compute(ev, C)["warden"]
    assert w["xp"] == C["warden"]["xp_correct_veto"] + C["warden"]["xp_wrong_veto"]
    assert w["record"] == {"right": 1, "wrong": 1, "neutral": 0, "pending": 1}


# ---------- Hunter's Patience ----------
from dreadfox import indicators as IND

PAT = C["patience"]


def _trend_bars(n=80, start=100.0, step=1.0, rng=2.0):
    out, c = [], start
    for i in range(n):
        c += step
        out.append({"date": f"d{i:03d}", "high": c + rng / 2, "low": c - rng / 2, "close": c})
    return out


def test_trend_health_up_and_down():
    up = IND.trend_health(_trend_bars(step=1.0), PAT)
    assert up["trend"] in ("up", "strong_up") and up["supertrend"]["direction"] == 1
    dn = IND.trend_health(_trend_bars(step=-1.0, start=200), PAT)
    assert dn["trend"] == "down" and dn["supertrend"]["direction"] == -1
    assert IND.trend_health(_trend_bars(n=30), PAT) is None          # too little history


def test_rsi_and_adx_ranges():
    closes = [float(b["close"]) for b in _trend_bars(step=1.0)]
    assert IND.rsi(closes) > 90                                          # straight line up
    assert IND.adx(_trend_bars(step=1.0)) > 40                           # strong trend


def test_trend_stop_breathes_with_volatility_and_trend():
    th = {"trend": "strong_up", "atr": 5.0, "atr_pct": 5.0}
    s0 = signals.trend_stop(100, 104, th, PAT, IP)                       # +4% < 1x ATR (5%): no stop yet
    assert not s0["active"]
    s1 = signals.trend_stop(100, 130, th, PAT, IP)                       # strong: 130 - 3x5 = 115
    assert s1["stop"] == 115.0
    s2 = signals.trend_stop(100, 130, {**th, "trend": "weakening"}, PAT, IP)   # weakening: 130 - 1.5x5
    assert s2["stop"] == 122.5
    s3 = signals.trend_stop(100, 106, {**th, "trend": "down"}, PAT, IP)  # 106-5 = 101 > floor 100.5
    assert s3["stop"] == 101.0
    s4 = signals.trend_stop(100, 106, {**th, "trend": "up"}, PAT, IP)    # 106-12.5 < floor: Oath floor
    assert s4["stop"] == 100.5


def test_time_stop_skipped_when_protected():
    bars = [{"high": 101} for _ in range(12)]
    m = signals.manage({"entry": 100, "stop": None}, bars, 100.5, S, IP, protected=True)
    assert m["action"] == "hold" and "Patience" in m["reason"]


def test_uptrend_holding_is_protected_from_trims_and_stretch_partial():
    from dreadfox import raid
    acct = {"cash": 0, "positions": [{"symbol": "GD", "qty": 9, "avg_cost": 100.0, "price": 130.0}]}
    budgets = {"Defense": {"weight": 0.2, "budget": 100.0, "invested": 1170.0, "room": -1070.0, "scored": True},
               "Technology": {"weight": 0.8, "budget": 4000.0, "invested": 0.0, "room": 4000.0, "scored": True}}
    th = {"trend": "strong_up", "adx": 35, "rsi": 70, "stretch_atr": 1.0, "atr_pct": 3.0, "ema20": 120.0,
          "atr": 3.9, "supertrend": {"direction": 1}, "low": 128, "prev_close": 128, "close": 130}
    row = raid.holdings_review(C, acct, budgets, {}, {}, {"GD": th})[0]
    assert row["council"].startswith("protected") and "patience" not in row
    row = raid.holdings_review(C, acct, budgets, {}, {}, {"GD": {**th, "rsi": 85}})[0]
    assert row["patience"].startswith("take_partial") and row["partial_qty"] == 3
    row = raid.holdings_review(C, acct, budgets, {}, {}, {"GD": {**th, "trend": "down"}})[0]
    assert not row.get("council", "").startswith("protected")


def test_classify_miner_funds():
    k = classify.classify("X", F(*FUND, "X provides 2x leveraged exposure to an index of gold miners."), C)
    assert (k["sector"], k["item_type"]) == ("Gold & Silver Miners", "leveraged")


def test_the_watcher_levels_the_fox_up_when_every_gate_is_met(monkeypatch, tmp_path):
    events = []
    ready = {"promotion_ready": True, "approved_level": 1, "promotion_checks": {}}
    after = {"promotion_ready": False, "approved_level": 2, "title": "Cutpurse", "hp": 4050.0,
             "next_level_at": 7000.0, "level": 2}
    monkeypatch.setattr(game, "cfg", lambda: {**C, "level_ups": {"automatic": True}})
    monkeypatch.setattr(game, "load_account", lambda c: (None, None))
    monkeypatch.setattr(game, "read_journal", lambda: [])
    monkeypatch.setattr(game, "compute", lambda j, c, a=None, p=None: ready)
    monkeypatch.setattr(game, "append", lambda ev, **k: events.append((ev, k)))
    monkeypatch.setattr(game, "sync", lambda: {"sheet": after})
    import dreadfox.chat as chat, dreadfox.notify as notify
    monkeypatch.setattr(chat, "append", lambda *a, **k: None)
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    sheet = game.level_up_if_ready()
    assert events and events[0][0] == "level_up" and events[0][1]["level"] == 2
    assert events[0][1]["approved_by"] == "user_setting" and sheet["level"] == 2
    monkeypatch.setattr(game, "cfg", lambda: {**C, "level_ups": {"automatic": False}})
    assert game.level_up_if_ready() is None and len(events) == 1         # switched off: no promotion
