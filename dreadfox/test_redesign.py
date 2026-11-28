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
    u = game.slot_usage(["MU", "SPCX", "NVDA", "GD"], 1, C)          # 4 blades, 3 weapon slots at L1
    assert u["weapon"]["used"] == 4 and u["weapon"]["cap"] == 3
    assert u["weapon"]["encumbered"] and u["weapon"]["full"]
    u = game.slot_usage(["SCHD", "JEPI", "DIVO"], 1, C)
    assert u["armor"]["full"] and not u["armor"]["encumbered"]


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
    assert (k["sector"], k["item_type"]) == ("Metals - Gold", "dividend_stock")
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
