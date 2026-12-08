"""Skins: DreadFox (no change) and Swifty (words, art, colours, kinds, elements, prompts), chosen per machine."""
import json
import os
import shutil
import subprocess

import pytest

from dreadfox import kinds, skin


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.delenv("DREADFOX_SKIN", raising=False)
    monkeypatch.setattr(skin, "STATE_FILE", tmp_path / "skin.json")
    skin._choice_cache["mtime"] = None
    yield tmp_path
    skin._choice_cache["mtime"] = None


@pytest.fixture
def swifty(monkeypatch):
    monkeypatch.setenv("DREADFOX_SKIN", "swifty")


def test_first_start_has_no_choice_and_dreadfox_changes_nothing(state):
    assert not skin.chosen() and skin.current() == "dreadfox"
    s = "The Dread Fox crowned an enchanted item; the Warden hunts."
    assert skin.t(s) == s and skin.prompt_note("fox") == "" and skin.color("#d9a441") == "#d9a441"
    assert skin.choose("swifty") == "swifty" and skin.chosen() and skin.current() == "swifty"
    assert json.loads(skin.STATE_FILE.read_text())["skin"] == "swifty"
    with pytest.raises(ValueError):
        skin.choose("pirate")


def test_toggle_flips_between_the_two_looks(state):
    assert skin.other() == "swifty"
    skin.choose(skin.other())
    assert skin.current() == "swifty" and skin.other() == "dreadfox"
    skin.choose(skin.other())
    assert skin.current() == "dreadfox"


@pytest.mark.parametrize("src,want", [
    ("The Dread Fox raids with the Warden.", "Swifty sorties with Overwatch."),
    ("the Fox's forge", "Swifty's mission planning"),
    ("🗡 Enchanted Items", "🛩 Drones"),
    ("an enchanted item was crowned champion", "a drone was commissioned ace"),
    ("Hunter's Patience", "Holding Pattern"),
    ("Oath of the Iron Purse", "Hold the Line"),
    ("(the Oath stands)", "(Hold the Line stands)"),
    ("War Council: Fox", "Theater Command: Swifty"),
    ("Tide Harvest skill", "Supply Drop tactic"),
    ("THE FOX", "SWIFTY"),
    ("Re-hunt", "Re-sweep"),
    ("Night Watch → Elder Warden", "Spotter → Overwatch Actual"),
    ("mana 3,200", "fuel 3,200"),
])
def test_swifty_words(swifty, src, want):
    assert skin.t(src) == want


@pytest.mark.parametrize("s", ["spells.twilight_exit", "dreadfox/skills.json", "dreadfox-warden.service",
                               "FoxWorx", "warden.hunt_quota", "foxhunt", "crowd", "toward a reward"])
def test_identifiers_paths_and_other_words_are_left_alone(swifty, s):
    assert skin.t(s) == s


def test_translation_is_stable(swifty):
    """Translating twice changes nothing more (the browser re-reads text it already translated)."""
    for src, _ in skin.words():
        once = skin.t(src)
        assert skin.t(once) == once, (src, once)


def test_kinds_and_elements_keep_their_keys(swifty):
    t = kinds.table()
    assert set(t) == set(kinds.KINDS)
    assert t["spell"][0] == "Afterburner" and t["spell"][2] == kinds.KINDS["spell"][2]
    assert kinds.label("hex") == "💣 Bomber"
    c = {"elements": {"Technology": {"name": "Lightning", "icon": "⚡", "color": "#123456"}}}
    el = skin.element(c, "Technology")
    assert el == {"name": "Signal Corps", "icon": "📡", "color": "#123456"}
    assert c["elements"]["Technology"]["name"] == "Lightning"          # config is never changed


def test_colours_repaint_the_accent_but_gains_stay_gold(swifty):
    assert skin.color("#d9a441") == "#b07cff" and skin.color("#D9A441") == "#b07cff"
    assert skin.color("#d9a440") == "#d9a440"                          # the health bar's gold (gains)
    assert skin.color("#7ed957") == "#7ed957"


def test_swifty_has_its_own_art_for_every_animation():
    base = sorted(p.name for p in (skin.HERE / "assets" / "anim").glob("*.webp"))
    assert base and all((skin.SKINS_DIR / "swifty" / "anim" / n).is_file() for n in base)
    assert skin.anim("idle", "swifty").parent == skin.SKINS_DIR / "swifty" / "anim"
    assert skin.anim("idle", "dreadfox").parent == skin.HERE / "assets" / "anim"
    assert skin.icon("swifty") != skin.icon("dreadfox")


def test_prompt_notes_explain_the_words_and_keep_the_commands(swifty):
    fox, owl = skin.prompt_note("fox"), skin.prompt_note("warden")
    assert "you are **Swifty**" in fox and "skins/swifty/persona.md" in fox and "*drone* = enchanted item" in fox
    assert "Type commands with their original names" in fox
    assert "you are **Overwatch**" in owl
    assert (skin.HERE / "skins" / "swifty" / "persona.md").is_file()
    out = subprocess.run([shutil.which("python3") or "python3", "-m", "dreadfox.skin", "note", "fox"],
                         capture_output=True, text=True, cwd=skin.HERE.parent,
                         env={**os.environ, "DREADFOX_SKIN": "swifty"})
    assert "Swifty look" in out.stdout


def test_raw_pauses_translation(swifty):
    with skin.raw():
        assert skin.t("the Fox") == "the Fox" and skin.color("#d9a441") == "#d9a441"
        assert skin.color("#d9a441", "swifty") == "#b07cff"             # explicit skin: the chooser's cards
    assert skin.t("the Fox") == "Swifty"


def test_browser_gets_the_skin_and_its_colours(swifty):
    from dreadfox import web
    html = web.index_html().decode()
    assert "window.SKIN = " in html and '"id": "swifty"' in html
    model = web.skin_model()
    assert model["chosen"] and ["the Dread Fox", "Swifty"] in model["words"]
    assert {k["id"] for k in model["skins"]} == {"dreadfox", "swifty"}
    css = web.skin_static("app.css", b":root { --gold:#d9a441; --text:#E8D9B0; }").decode()
    assert css == ":root { --gold:#b07cff; --text:#ece6f5; }"
    assert web.skin_static("other.js", b"#d9a441") == b"#d9a441"


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_browser_translation_matches_the_desktop(swifty):
    """app.js builds its regex from the same word list: same results as skin.t()."""
    from dreadfox import web
    js = (skin.HERE / "web" / "app.js").read_text()
    start = js.index("const skinRx")
    end = js.index("const SKIP")
    samples = ["The Dread Fox raids with the Warden.", "🗡 Enchanted Items", "spells.twilight_exit",
               "dreadfox/skills.json", "War Council: Fox", "an enchanted item was crowned champion",
               "Hunter's Patience, THE FOX, Re-hunt", "foxhunt crowd"]
    prog = (f"const SK = {json.dumps(web.skin_model())};\n" + js[start:end]
            + f"\nconsole.log(JSON.stringify({json.dumps(samples)}.map(sk)));")
    out = subprocess.run(["node", "-e", prog], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [skin.t(s) for s in samples]


@pytest.mark.skipif(not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"), reason="needs a display")
def test_desktop_hook_translates_labels_but_not_entries(swifty, monkeypatch):
    import tkinter as tk
    monkeypatch.setattr(skin, "_installed", False)
    saved = (tk.Misc._options, tk.Text.insert, tk.Listbox.insert, tk.Wm.wm_title, tk.Wm.title, tk.Misc.option_add)
    from tkinter import ttk
    saved_fmt = ttk._format_optdict
    try:
        skin.install_tk()
        root = tk.Tk()
        root.withdraw()
        lb = tk.Label(root, text="🦉 The Warden", fg="#d9a441")
        assert lb.cget("text") == "🛰 Overwatch" and lb.cget("fg") == "#b07cff"
        e = tk.Entry(root)
        e.insert(0, "the Fox")
        assert e.get() == "the Fox"
        tx = tk.Text(root)
        tx.insert("end", "the Fox crowns")
        assert tx.get("1.0", "end-1c") == "Swifty commissions"
        root.title("Dread Fox Trader")
        assert root.title() == "Swifty Trader"
        root.destroy()
    finally:
        (tk.Misc._options, tk.Text.insert, tk.Listbox.insert, tk.Wm.wm_title, tk.Wm.title, tk.Misc.option_add) = saved
        ttk._format_optdict = saved_fmt
