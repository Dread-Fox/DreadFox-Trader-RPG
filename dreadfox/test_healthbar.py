from dreadfox.game import health_bar, _split_segments


def sheet(cash, positions):
    return {"account": {"cash": cash, "positions": positions}, "hp": 0, "open_trades": []}


P = lambda s, q, c, px: {"symbol": s, "qty": q, "avg_cost": c, "price": px}


def test_three_buckets_no_netting():
    # one big loser + two small winners: net is negative, but gold must still show
    hb = health_bar(sheet(1000, [P("A", 10, 100, 90), P("B", 5, 100, 102), P("C", 5, 100, 101)]), 2000, color=False)
    assert hb["loss_pnl"] == -100 and hb["gain_pnl"] == 15 and hb["unrealized"] == -85
    assert hb["seg_gold"] > 0 and hb["seg_red"] > 0 and hb["seg_cash"] > 0
    assert hb["bar"] == "#" * hb["seg_cash"] + "+" * hb["seg_gold"] + "-" * hb["seg_red"]


def test_all_cash_at_peak_is_full_green():
    hb = health_bar(sheet(2000, []), 2000, color=False)
    assert hb["bar"] == "#" * 40 and hb["seg_gold"] == hb["seg_red"] == hb["seg_damage"] == 0


def test_fill_is_hp_vs_peak_and_damage_shows():
    s = sheet(1000, [P("A", 10, 100, 80)])                 # equity 1800
    s["peak_hp"] = 2400                                    # 25% below peak
    hb = health_bar(s, 2000, color=False)
    assert hb["filled"] == 30 and hb["seg_damage"] == 10
    assert hb["seg_cash"] + hb["seg_gold"] + hb["seg_red"] == 30 and hb["bar"].endswith("." * 10)


def test_tiny_bucket_stays_visible():
    assert _split_segments(20, [3000, 5, 0]) == [19, 1, 0]


def test_flat_position_counts_as_gold():
    hb = health_bar(sheet(100, [P("A", 1, 50, 50)]), 2000, color=False)
    assert hb["seg_gold"] >= 1 and hb["seg_red"] == 0


def test_watcher_refresh_keeps_connector_buying_power(tmp_path, monkeypatch):
    from dreadfox import game
    monkeypatch.setattr(game, "STATE", tmp_path)
    monkeypatch.setattr(game, "ACCOUNT", tmp_path / "account.json")
    pos = [P("LHX", 2, 262.5, 261.0)]
    # Fox run (connector): cash + buying power
    game.write_account({"cash": 1494.60, "positions": pos, "buying_power": 11519.80,
                        "buying_power_futures": 2879.95})
    # watcher refresh: real cash only, no buying power
    snap = game.write_account({"cash": 1494.60, "positions": pos})
    assert snap["total_value"] == round(1494.60 + 2 * 261.0, 2)          # HP = cash + holdings, not buying power
    assert snap["buying_power_futures"] == 2879.95 and snap["buying_power"] == 11519.80


def test_mana_is_separate_from_hp():
    s = {"account": {"cash": 1000, "positions": [P("A", 10, 100, 100)], "buying_power": 3000},
         "hp": 0, "open_trades": [], "peak_hp": 2000}
    hb = health_bar(s, 2000, color=False)
    assert hb["equity"] == 2000 and hb["filled"] == 40                    # HP at peak: full
    assert hb["mana"] == 3000 and hb["mana_segments"] == 30               # 3000 free of 3000 + 1000 invested
    assert hb["borrowed"] == 0


def test_mana_nearly_empty_when_margin_is_used_up():
    s = {"account": {"cash": -7865.73, "positions": [P("MU", 14, 641.4, 645.66), P("SPCX", 13, 132.64, 132.63)],
                     "buying_power": 129.21}, "hp": 0, "open_trades": [], "peak_hp": 3400}
    hb = health_bar(s, 2000, color=False)
    assert hb["mana_segments"] == 1                                       # ~1% left: one sliver
    assert hb["borrowed"] == 7865.73


def test_a_damaged_account_file_heals_on_the_next_write(tmp_path, monkeypatch):
    import json
    from dreadfox import game
    monkeypatch.setattr(game, "STATE", tmp_path)
    monkeypatch.setattr(game, "ACCOUNT", tmp_path / "account.json")
    pos = [P("LHX", 2, 262.5, 261.0)]
    game.write_account({"cash": 100.0, "positions": pos, "buying_power": 500.0})
    # 2026-12-01: two writers at once left an older copy's tail after the end ("Extra data"); every page broke
    game.ACCOUNT.write_text(game.ACCOUNT.read_text() + '"buying_power_live": 705.05,\n  "pending_deposits": 845.0\n}')
    snap = game.write_account({"cash": 120.0, "positions": pos})
    assert json.loads(game.ACCOUNT.read_text())["cash"] == 120.0 and snap["buying_power"] == 500.0
    assert not list(tmp_path.glob(".account.json.*.tmp"))                # the temp file was renamed into place


def test_one_glitched_reading_never_sets_a_false_peak(tmp_path, monkeypatch):
    import json
    from dreadfox import game
    monkeypatch.setattr(game, "PEAK", tmp_path / "peak.json")
    t = lambda m: f"2026-12-02T05:{m:02d}:00+00:00"
    assert game.update_peak(4300.0, t(0)) == 4300.0                  # first reading
    assert game.update_peak(7241.94, t(1)) == 4300.0                 # a glitch: pending only
    assert game.update_peak(3621.0, t(2)) == 4300.0                  # the next reading is back down: forgotten
    assert "pending" not in json.loads(game.PEAK.read_text())
    assert game.update_peak(4400.0, t(3)) == 4300.0                  # a real new high...
    assert game.update_peak(4450.0, t(4)) == 4300.0                  # ...not yet held 2 minutes
    assert game.update_peak(4420.0, t(6)) == 4400.0                  # held: the lowest confirmed reading counts
