"""Every setting in config.json must be editable in the Control panel."""
import json

from dreadfox import control_panel as cp, game

C = game.cfg()


def test_named_fields_point_at_real_settings():
    leaves = set(cp.config_leaves(C))
    assert [f[1] for f in cp.FIELDS if f[1] not in leaves] == []


def test_every_setting_has_an_editor():
    from dreadfox import spells
    named = {f[1] for f in cp.FIELDS} | {r["path"] for r in spells.listing(C)}
    for path in cp.config_leaves(C):
        if path in named or cp.covered_elsewhere(path):
            continue
        # everything else is rendered by the "All settings" tab with an editor for its type
        v = cp.get_path(C, path)
        assert cp.kind_of(v) in ("bool", "int", "num", "text", "json"), path
        if cp.kind_of(v) == "json":
            assert json.loads(json.dumps(v)) == v


def test_unenforced_settings_are_flagged():
    assert not cp.not_enforced("daily_loss_limit.pct_of_hp")
    assert not cp.not_enforced("leveraged_exit.cutoff_mt")
    assert cp.not_enforced("orderbook.window_pct")
    assert not cp.not_enforced("orderbook.ignore_levels_below_pct_of_largest")    # the Battlefield uses it
    assert not cp.not_enforced("warden.xp_correct_veto")
    assert not cp.not_enforced("warden.enabled")
    assert not cp.not_enforced("iron_purse.enabled")


def test_every_spell_switch_is_a_real_setting():
    from dreadfox import spells
    leaves = set(cp.config_leaves(C))
    assert [r["path"] for r in spells.listing(C) if r["path"] not in leaves] == []
