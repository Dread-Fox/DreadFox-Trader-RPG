"""Skins: the look the user picks the first time the app starts (DreadFox or Swifty).

A skin changes only what the user sees and how the characters talk: words, art, the accent colour, the
item kinds and sector elements, and the Fox's and the Warden's persona. Commands, settings keys, files,
config.json and every rule stay DreadFox's, so the two skins run the same strategy code.

The choice is per machine (dreadfox/state/skin.json, never committed) and can be changed later in
Control (the app restarts in the new look).

  python -m dreadfox.skin                  which skin is active
  python -m dreadfox.skin set swifty|dreadfox
  python -m dreadfox.skin note fox|warden  the prompt section for this skin (empty for DreadFox)
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKINS_DIR = HERE / "skins"
STATE_FILE = HERE / "state" / "skin.json"
DEFAULT = "dreadfox"

# DreadFox itself is the base: no data file, nothing to translate.
BASE = {"label": "DreadFox", "name": "Dread Fox", "app_title": "Dread Fox", "warden": "the Warden",
        "tagline": "A sly fox outlaw raiding the markets, watched by a stern old owl.", "words": [],
        "palette": {}, "kinds": {}, "elements": {}, "glossary": []}

_choice_cache = {"mtime": None, "value": None}
_raw = [0]                                                # >0: translation paused (the chooser shows both skins)


# ---------------------------------------------------------------- which skin
def available() -> list:
    """['dreadfox', 'swifty', ...]: DreadFox first, then every folder under skins/ with a skin.json."""
    return [DEFAULT] + sorted(p.name for p in SKINS_DIR.glob("*") if (p / "skin.json").is_file())


def chosen() -> bool:
    """True once the user has picked a skin on this machine (the first start asks until then)."""
    return bool(os.environ.get("DREADFOX_SKIN")) or STATE_FILE.is_file()


def current() -> str:
    """The active skin. DREADFOX_SKIN overrides the saved choice (tests, one-off previews)."""
    env = os.environ.get("DREADFOX_SKIN", "").strip().lower()
    if env:
        return env if env in available() else DEFAULT
    try:
        m = STATE_FILE.stat().st_mtime
    except OSError:
        return DEFAULT
    if _choice_cache["mtime"] != m:                       # re-read only when the file changed
        try:
            v = json.loads(STATE_FILE.read_text()).get("skin", DEFAULT)
        except (OSError, ValueError, AttributeError):
            v = DEFAULT
        _choice_cache.update(mtime=m, value=v if v in available() else DEFAULT)
    return _choice_cache["value"]


def other(name: str | None = None) -> str:
    """The look a one-click toggle switches to (like light/dark mode): the next skin after `name`, wrapping round."""
    names = available()
    name = name or current()
    return names[(names.index(name) + 1) % len(names)] if name in names else DEFAULT


def choose(name: str) -> str:
    name = (name or "").strip().lower()
    if name not in available():
        raise ValueError(f"unknown skin '{name}' (one of {', '.join(available())})")
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"skin": name, "chosen_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}))
    tmp.replace(STATE_FILE)
    _choice_cache["mtime"] = None
    return name


@lru_cache(maxsize=None)
def data(name: str | None = None) -> dict:
    name = name or DEFAULT
    if name == DEFAULT:
        return BASE
    d = json.loads((SKINS_DIR / name / "skin.json").read_text())
    return {**BASE, **{k: v for k, v in d.items() if not k.startswith("_")}}


def info(name: str | None = None) -> dict:
    """What the chooser shows for a skin."""
    name = name or current()
    d = data(name)
    return {"id": name, "label": d["label"], "name": d["name"], "app_title": d["app_title"],
            "warden": d["warden"], "tagline": d["tagline"]}


class raw:
    """with skin.raw(): ... shows text and colours exactly as given (no translation, no repainting)."""
    def __enter__(self):
        _raw[0] += 1

    def __exit__(self, *exc):
        _raw[0] -= 1


def active() -> bool:
    """True when a skin other than DreadFox is on (callers skip work otherwise)."""
    return current() != DEFAULT


# ---------------------------------------------------------------- words
def _variants(src: str, dst: str):
    yield src, dst
    if src[:1].islower():
        yield src[:1].upper() + src[1:], dst[:1].upper() + dst[1:]
    small = {"of", "the", "a", "an", "and", "to", "in", "on", "for"}
    cap = lambda x: " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(x.split(" ")))
    if " " in src and cap(src) != src:                    # Title Case: "Enchanted Items" -> "Drones"
        yield cap(src), cap(dst)
    if any(ch.isalpha() for ch in src) and src.upper() != src:
        yield src.upper(), dst.upper()


@lru_cache(maxsize=None)
def table(name: str) -> tuple:
    """(compiled regex, {phrase: replacement}) for a skin; every case variant spelled out."""
    pairs = {}
    for src, dst in data(name)["words"]:
        for s, d in _variants(src, dst):
            pairs.setdefault(s, d)
    if not pairs:
        return None, {}
    alts = "|".join(re.escape(s) for s in sorted(pairs, key=len, reverse=True))
    # whole words only; never inside identifiers, settings keys (a.b_c), paths (dir/file.ext) or units (x-y.service)
    rx = re.compile(rf"(?<![\w./@])(?:{alts})(?![\w@]|\.[A-Za-z_])")
    return rx, pairs


def words(name: str | None = None) -> list:
    """Every [phrase, replacement] with its case variants, longest first (the browser app uses this list)."""
    _, pairs = table(name or current())
    return [[s, pairs[s]] for s in sorted(pairs, key=len, reverse=True)]


@lru_cache(maxsize=4096)
def _t(name: str, text: str) -> str:
    rx, pairs = table(name)
    return rx.sub(lambda m: pairs[m.group(0)], text) if rx else text


def t(text, name: str | None = None):
    """Text as the active skin says it. Non-strings and DreadFox pass through untouched."""
    if not isinstance(text, str) or not text or (_raw[0] and name is None):
        return text
    name = name or current()
    if name == DEFAULT:
        return text
    return _t(name, text)


# ---------------------------------------------------------------- data tables
def kinds(base: dict, name: str | None = None) -> dict:
    """The item-kind table (kinds.KINDS) as this skin names it: {kind: (label, icon, what it is, naming hint)}."""
    over = data(name or current())["kinds"]
    if not over:
        return base
    out = {}
    for k, row in base.items():
        o = over.get(k)
        out[k] = (o[0], o[1], row[2], o[2]) if o else row
    return out


def element(c: dict, sector: str, name: str | None = None) -> dict:
    """A sector's element {name, icon, ...} as this skin shows it (config.json keeps DreadFox's)."""
    el = dict((c.get("elements") or {}).get(sector) or {})
    o = data(name or current())["elements"].get(sector)
    if o:
        el["name"], el["icon"] = o[0], o[1]
    return el


def color(hexcode, name: str | None = None):
    """A DreadFox palette colour as this skin paints it (anything else is returned as given)."""
    if not isinstance(hexcode, str) or (_raw[0] and name is None):
        return hexcode
    pal = data(name or current())["palette"]
    return pal.get(hexcode.lower(), hexcode) if pal else hexcode


def palette(name: str | None = None) -> dict:
    return dict(data(name or current())["palette"])


# ---------------------------------------------------------------- art
def anim_dir(name: str | None = None) -> Path:
    """Where the animations come from: the skin's own anim/ folder, else DreadFox's."""
    name = name or current()
    d = SKINS_DIR / name / "anim"
    return d if name != DEFAULT and d.is_dir() else HERE / "assets" / "anim"


def anim(key: str, name: str | None = None) -> Path:
    """One animation (.webp), falling back to DreadFox's art when the skin has no such file."""
    p = anim_dir(name) / f"{key}.webp"
    return p if p.is_file() else HERE / "assets" / "anim" / f"{key}.webp"


def icon(name: str | None = None) -> Path:
    name = name or current()
    p = SKINS_DIR / name / "icon.png"
    return p if name != DEFAULT and p.is_file() else HERE / "assets" / "icon.png"


# ---------------------------------------------------------------- prompts
def warden_persona(default: str, name: str | None = None) -> str:
    return data(name or current()).get("warden_persona") or default


def prompt_note(role: str = "fox", name: str | None = None) -> str:
    """The section added to the Fox's or the Warden's instructions for a non-DreadFox skin ('' for DreadFox)."""
    name = name or current()
    if name == DEFAULT:
        return ""
    d = data(name)
    gloss = ", ".join(f"*{a}* = {b}" for a, b in d["glossary"])
    if role == "warden":
        who = (f"In this install the user chose the **{d['label']}** look: you are **{d['warden']}** "
               f"({warden_persona('', name)}) and the Fox is **{d['name']}**. Speak in that voice.")
    else:
        who = (f"In this install the user chose the **{d['label']}** look: you are **{d['name']}**, not the Dread Fox. "
               f"Read `dreadfox/skins/{name}/persona.md` for who you are and how you talk, and speak in that voice. "
               f"The Warden is **{d['warden']}**.")
    return (f"\n\n## The {d['label']} look (read this first)\n{who}\n"
            f"Only the words change: commands, settings keys, files and every rule in these instructions stay exactly as written. "
            f"The app shows the user {d['label']}'s words, so the user may use them; they mean: {gloss}. "
            f"Type commands with their original names. Write to the user in {d['label']}'s words.\n")


# ---------------------------------------------------------------- desktop (Tk)
_TEXT_OPTS = ("-text", "-label", "-title", "-message", "-detail")
_COLOR_OPTS = {"-fg", "-bg", "-foreground", "-background", "-fill", "-outline", "-activeforeground",
               "-activebackground", "-highlightcolor", "-highlightbackground", "-selectforeground",
               "-selectbackground", "-insertbackground", "-disabledforeground", "-troughcolor",
               "-bordercolor", "-lightcolor", "-darkcolor", "-arrowcolor", "-fieldbackground", "-activefill",
               "-activeoutline"}
_installed = False


def _fix_opts(seq):
    """Translate text options and repaint palette colours in a flat Tk option list (-opt value -opt value)."""
    out = list(seq)
    for i in range(0, len(out) - 1):
        k = out[i]
        if not isinstance(k, str) or not k.startswith("-"):
            continue
        v = out[i + 1]
        if k in _TEXT_OPTS and isinstance(v, str):
            out[i + 1] = t(v)
        elif k in _COLOR_OPTS and isinstance(v, str):
            out[i + 1] = color(v)
    return tuple(out)


def install_tk():
    """Make every Tk/ttk widget created from now on speak and look like the active skin.

    Hooks the few places Tk options pass through (widget options, ttk options and styles, Text and Listbox
    inserts, window titles, option_add). Values the user types are never touched, nor Entry contents."""
    global _installed
    if _installed or not active():
        return
    import tkinter as tk
    from tkinter import ttk

    orig_options = tk.Misc._options

    def _options(self, cnf, kw=None):
        return _fix_opts(orig_options(self, cnf, kw))
    tk.Misc._options = _options

    orig_fmt = ttk._format_optdict

    def _format_optdict(optdict, script=False, ignore=None):
        return _fix_opts(orig_fmt(optdict, script, ignore))
    ttk._format_optdict = _format_optdict

    orig_text_insert = tk.Text.insert

    def text_insert(self, index, chars, *args):
        if not getattr(self, "skin_raw", False):
            chars = t(chars)
            args = tuple(t(a) if isinstance(a, str) and i % 2 == 1 else a for i, a in enumerate(args))
        return orig_text_insert(self, index, chars, *args)
    tk.Text.insert = text_insert

    orig_lb_insert = tk.Listbox.insert
    tk.Listbox.insert = lambda self, index, *elements: orig_lb_insert(self, index, *(t(e) for e in elements))

    orig_title = tk.Wm.wm_title
    tk.Wm.wm_title = tk.Wm.title = lambda self, string=None: orig_title(self, t(string))

    orig_option_add = tk.Misc.option_add
    tk.Misc.option_add = lambda self, pattern, value, priority=None: orig_option_add(self, pattern, color(value), priority)

    # message boxes and file dialogs pass through tk.Misc._options too
    _installed = True


# ---------------------------------------------------------------- CLI
def main(argv):
    if not argv:
        print(f"{current()}  ({info()['label']}{'' if chosen() else ', not chosen yet: the app asks at start'})")
        return 0
    if argv[0] == "set" and len(argv) == 2:
        print(f"skin: {choose(argv[1])} (restart the app to see it)")
        return 0
    if argv[0] == "list":
        for n in available():
            i = info(n)
            print(f"{n:10} {i['label']}: {i['tagline']}")
        return 0
    if argv[0] == "note":
        sys.stdout.write(prompt_note(argv[1] if len(argv) > 1 else "fox"))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
