from dreadfox.web.battle import battle_from_book, DEMO, DEMO_QUOTES

CFG = {"orderbook": {"ignore_levels_below_pct_of_largest": 5.0}}


def test_ladders_are_phantoms_and_real_levels_count():
    b = battle_from_book("AGQ", DEMO["AGQ"], DEMO_QUOTES["AGQ"], CFG)
    assert b["status"] == "ok" and b["best_bid"] == 29.45 and b["best_ask"] == 30.00
    assert b["phantom_cut"] == 10.0                                   # 5% of the 200-share wall
    ghosts = [r for r in b["bulls"] if not r["real"]]
    assert len(ghosts) == 1 and ghosts[0]["levels"] == 13 and ghosts[0]["qty"] == 13   # ladder merged
    assert [r["price"] for r in b["bulls"] if r["real"]] == [29.45, 29.10, 28.95]      # real troops not hidden
    assert b["real_bid"] == 29.45 and b["real_ask"] == 30.00 and b["real_mid"] == 29.725
    assert b["bull_power"] == round(11 * 29.45 + 100 * 29.10 + 60 * 28.95, 2)
    assert b["bear_power"] > b["bull_power"]                          # the 200-share wall still dominates


def test_power_share_and_verdict():
    book = {"bids": [{"price": "10", "quantity": 900}], "asks": [{"price": "10.02", "quantity": 100}]}
    b = battle_from_book("X", book, None, CFG)
    assert b["bull_share"] > 0.85 and b["verdict"] == "Bulls hold the field"


def test_window_limits_depth():
    book = {"bids": [{"price": "100", "quantity": 50}, {"price": "90", "quantity": 500}],
            "asks": [{"price": "100.2", "quantity": 50}]}
    b = battle_from_book("X", book, None, CFG, depth_pct=3.0)
    assert [r["price"] for r in b["bulls"]] == [100.0]                 # the 90 level is outside ±3%


def test_empty_book():
    assert battle_from_book("X", {"bids": [], "asks": []}, None, CFG)["status"] == "empty"


def test_robinhood_price_dict_format():
    book = {"bids": [{"price": {"amount": "5.00"}, "quantity": 10}], "asks": [{"price": {"amount": "5.10"}, "quantity": 10}]}
    assert battle_from_book("X", book, None, CFG)["mid"] == 5.05
