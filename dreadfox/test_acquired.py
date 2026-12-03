"""Inventory attribution: which strategy bought a holding, or (Master acquisition) when the user bought most."""
from dreadfox import acquired


def J(*evs):
    return [dict(e) for e in evs]


def test_master_acquisition_when_the_user_bought_most():
    lots = acquired.fox_lots(J({"event": "open", "trade_id": "R1", "symbol": "MU", "qty": 4, "rationale": "dip bounce"}))
    a = acquired.acquisition("MU", 14, lots)
    assert a["master"] and a["label"] == acquired.MASTER and a["user"] == 10


def test_the_majority_strategy_names_the_holding():
    lots = acquired.fox_lots(J(
        {"event": "open", "trade_id": "R1", "symbol": "LHX", "qty": 6, "rationale": "breakout on volume"},
        {"event": "pyramid_add", "symbol": "LHX", "qty": 3, "rationale": "add on pullback"},
        {"event": "open", "trade_id": "R2", "symbol": "LHX", "qty": 1, "rationale": "Tide Harvest: ex-date"}))
    a = acquired.acquisition("LHX", 12, lots)              # 10 by the Fox, 2 by the user
    assert not a["master"] and a["label"] == "Fox Classic: breakout" and a["user"] == 2


def test_closed_trades_do_not_count_and_sold_shares_scale_down():
    lots = acquired.fox_lots(J(
        {"event": "open", "trade_id": "R1", "symbol": "AU", "qty": 5, "rationale": "reversal"},
        {"event": "close", "trade_id": "R1"},
        {"event": "open", "trade_id": "R2", "symbol": "AU", "qty": 10, "rationale": "dip"}))
    a = acquired.acquisition("AU", 4, lots)                # only R2 is open; 4 of its 10 shares are left
    assert a["label"] == "Fox Classic: dip-bounce" and a["user"] == 0


def test_enchanted_item_and_quick_strike_labels():
    assert acquired.label_for("", "scalp") == "⚡ Quick Strike"
    assert "Allocation" in acquired.label_for("allocation buy; grandfathered")
    assert acquired.label_for("gadget:G-nope Warp Axe").startswith(("Warp Axe", "✦", "an enchanted"))


def test_active_strategies_reads_skills_and_spells_by_their_switches():
    """The inventory/loadout list: built-in skills (dividend capture, scalping) are no longer spells."""
    from dreadfox import acquired, game
    c = game.cfg()
    c["dividend_capture"]["enabled"] = True
    c["scalping"]["enabled"] = True
    import unittest.mock as m
    with m.patch.object(game, "cfg", lambda: c):
        rows = acquired.active_strategies()
    assert any(r[2] == "tide_harvest" for r in rows) and any(r[2] == "scalper" for r in rows)
