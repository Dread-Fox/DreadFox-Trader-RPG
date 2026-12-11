"""Spells: the Fox's hard-coded powers (Control -> Spells).

A spell is code, not advice: it is enforced by the broker's guards or the watcher whatever the AI
thinks, on every order path (the Fox's own orders, virtual trailing orders, enchanted items). Each spell has one
switch, and that switch is the setting the code actually reads, so turning a spell off really turns it off.

The test (the user's rule, 2026-12-02): a spell is code that ACTS by itself, refusing, placing, cancelling or moving
orders whatever the Fox decides. Code that only computes numbers for the Fox to weigh (War Council, Dip Hunter, Market
Scanner, Hunter's Patience advice, Quick Strikes, Tide Harvest) is a built-in skill (skills.py); a wake-up alarm
(Windfall) is a trigger (Control -> Triggers).

Spells are distinct from:
  enchanted items  independent trading scripts the item watcher runs (gadgets.py, gadget_exec.py)
  skills           layers of instructions on the Fox's prompt before he decides (skills.py), never enforced by code

Spell suggestions (the user's rule, 2026-12-02): the Fox cannot write a spell, but he can SUGGEST one, from a
pattern in his memory (citing its ids) or from a conversation the user started (quoting them). A suggestion is only
saved as "waiting for your review"; the user approves or rejects it in Control -> Spells. Approved means "build it":
it goes on the to-build list for whoever changes the code, and becomes a real spell (with a switch) once built.

  python -m dreadfox.spells                         list every spell and whether it is on
  python -m dreadfox.spells suggestions             the suggestions: waiting, approved (to build), built, rejected
  python -m dreadfox.spells suggest '<json>'        the Fox suggests a spell (waits for the user's review)
  python -m dreadfox.spells built SUG-ID SPELL_ID   mark an approved suggestion as built (after the code change)

On the user's command (the user's rules, 2026-12-09 and 2026-12-10): when the user tells him to in chat, the Fox
switches spells on and off, tunes their numbers, and creates or edits ANY KIND of custom spell from the user's own
description; each waits as a card in the chat until the user presses Yes (dreadfox/confirmations.py). Each action
quotes the user's words, and dreadfox/command.py checks they are really in the user's recent chat messages. A custom
spell is a RULE (dreadfox/spell_rules.py has the format), never code: a guard the broker's guard enforces on every
order (refuse matching orders, or buys past a cap, optionally only while conditions hold), or an action the watcher
runs by itself on every poll (sell, trailing stop, raise the stop, buy, or alert, on every holding or watchlist
ticker whose conditions hold: strategy conditions such as pivots, Fibonacci, RSI, position and account facts,
time). Every order an action spell places passes the broker's guards and the Oath. Only what the rule format can't
express still goes through suggest -> the user's review -> built in code.
("WORDS" = the user's words from chat, quoted exactly):
  python -m dreadfox.spells switch SPELL_ID on|off "WORDS"
  python -m dreadfox.spells set SPELL_ID KEY VALUE "WORDS"      a number of the spell's (e.g. brink_ward block_pct 8)
  python -m dreadfox.spells preview '<json>'                    what a spell would do (plain words, tickers, now)
  python -m dreadfox.spells script-test '<json>'                run a drafted script spell once, sandboxed (nothing kept)
  python -m dreadfox.spells secrets                             the names of the secrets script spells can get
  python -m dreadfox.spells create '<json>' "WORDS"             a custom spell, guard or action (dreadfox/spell_rules.py)
  python -m dreadfox.spells edit CS-ID '<json>' "WORDS"         replace a custom spell's rule
"""
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dreadfox import game

# id: (icon, name, kind, switch path, what it does, where the code enforces it)
SPELLS = {
    "iron_purse": ("⚜", "Oath of the Iron Purse", "guard", "iron_purse.enabled",
                   "Never sell below cost. No stop at entry; once a position is up activate_pct a stop locks a "
                   "growing share of the best gain and is only ever raised.",
                   "broker: every sell is refused below the Oath's floor (orders, virtual trailing orders, items); "
                   "the watcher ratchets the stops"),
    "brink_ward": ("🛡", "Brink Ward", "guard", "brink_ward.enabled",
                   "Margin-call guard: below block_pct of equity no new buys; below sell_pct positions in gain are "
                   "sold by trailing stop until the cushion is back.",
                   "broker guard refuses buys; the watcher sells"),
    "daily_loss_ward": ("🩸", "Daily Loss Ward", "guard", "daily_loss_limit.enabled",
                        "Equity down pct_of_hp since the day's first poll: no new buys until tomorrow (exits and "
                        "stops still work).",
                        "broker guard refuses buys; the watcher alerts"),
    "twilight_exit": ("🌆", "Twilight Exit", "guard", "leveraged_exit.enabled",
                      "Leveraged ETFs that do not trade overnight are sold before the evening cutoff, staggered "
                      "above market, asking before any loss.",
                      "the watcher sells before the cutoff"),
    "patience_stops": ("🌲", "Patience Stops", "guard", "patience.enabled",
                       "Stops scale with the trend (daily ATR: wider in a strong uptrend, tighter as it weakens), and "
                       "the Brink Ward does not sell winners in an uptrend.",
                       "the watcher places and raises the stops; the Brink Ward skips protected winners"),
    "quick_strike_autopilot": ("⚡", "Quick Strike Autopilot", "automation", "scalping.autopilot",
                               "When a Quick Strike is ready the watcher buys it and places its target itself, "
                               "instead of waking the Fox. Needs the Quick Strikes skill on.",
                               "the watcher places the orders (every guard and the Oath still apply)"),
}
KINDS = {"guard": "Guards (block, force or move orders)", "automation": "Automations (code trades by itself)",
         "custom": "Custom guards (made on your command; the broker refuses matching orders)",
         "custom_action": "Custom actions (made on your command; the watcher acts by itself)",
         "custom_script": "Script spells (the Fox's Python tools on your command; sandboxed, your Yes on the exact code)"}


def _get(c: dict, path: str):
    d = c
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return True                                   # a missing switch means on (the code's default)
        d = d[k]
    return bool(d)


def is_on(spell: str, c: dict | None = None) -> bool:
    c = c or game.cfg()
    if spell in SPELLS:
        return _get(c, SPELLS[spell][3])
    return bool(_custom(c)[spell].get("enabled", True))


def listing(c: dict | None = None) -> list:
    """Every spell with its switch's current value (for both apps and the Fox): built-in ones, then custom guards."""
    c = c or game.cfg()
    rows = [{"id": k, "icon": v[0], "name": v[1], "kind": v[2], "path": v[3], "desc": v[4], "enforced_by": v[5],
             "on": _get(c, v[3])} for k, v in SPELLS.items()]
    order = {"guard": 0, "action": 1, "script": 2}
    for k, r in sorted(_custom(c).items(), key=lambda kv: order.get(kv[1].get("kind", "guard"), 0)):
        kind = r.get("kind", "guard")
        rows.append({"id": k, "icon": r.get("icon") or "🔮", "name": r["name"],
                     "kind": {"action": "custom_action", "script": "custom_script"}.get(kind, "custom"),
                     "path": f"custom_spells.{k}.enabled", "desc": describe({**r, "id": k}),
                     "enforced_by": {"action": "the watcher checks it every poll and places the orders itself (every "
                                               "guard and the Oath still apply)",
                                     "script": f"the watcher runs {r.get('file', 'its file')} sandboxed (SHA-256 "
                                               f"{str(r.get('sha256', ''))[:12]}…); the app places any orders it asks "
                                               "for through every guard and the Oath"}.get(
                         kind, "broker guard refuses matching orders (every order path)")
                     + (f" · made by the Fox on your command: “{r['user_words'][:120]}”" if r.get("user_words") else ""),
                     "on": bool(r.get("enabled", True))})
    return rows


# ---------------- custom guard spells (the Fox makes them on the user's command) ----------------
CUSTOM_FORMAT = "see dreadfox/spell_rules.py (guards and actions, with conditions)"


def _custom(c: dict | None = None) -> dict:
    return (c or game.cfg()).get("custom_spells") or {}


def describe(r: dict) -> str:
    from dreadfox import spell_rules
    return spell_rules.describe(r)


def validate_custom(p: dict) -> dict:
    """Any kind of spell the user described: a guard or an action (dreadfox/spell_rules.py)."""
    from dreadfox import spell_rules
    return spell_rules.validate(p)


def _in_window(w: dict | None, now=None) -> bool:
    if not w:
        return True
    from zoneinfo import ZoneInfo
    t = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York")).strftime("%H:%M")
    return w["from"] <= t < w["to"] if w["from"] <= w["to"] else (t >= w["from"] or t < w["to"])


def custom_block(symbol: str, side: str, qty: float, price: float, held_qty=None, equity=None, c=None, now=None):
    """The broker's guard asks: the reason a custom guard spell refuses this order, or None.
    held_qty / equity: callables (only called when a cap needs them)."""
    c = c or game.cfg()
    sym = symbol.upper()
    for k, r in _custom(c).items():
        if not r.get("enabled", True) or r.get("kind", "guard") != "guard" or r.get("side", "buy") not in (side, "both"):
            continue
        if r.get("tickers") and sym not in r["tickers"]:
            continue
        if r.get("sectors") and game.asset_info(sym, c)["sector"] not in r["sectors"]:
            continue
        if not _in_window(r.get("window_et"), now):
            continue
        if r.get("when"):                               # only while its conditions hold
            from dreadfox import spell_rules
            if not spell_rules.guard_holds(r, sym, price, held_qty, equity, now):
                continue
        tag = f"{r.get('icon') or '🔮'} spell {r['name']} ({k})"
        if r.get("refuse"):
            return f"{tag}: {describe(r)}"
        if side != "buy":
            continue
        after = (float(held_qty() if callable(held_qty) else held_qty or 0) + qty) * price
        cap = r.get("max_position_dollars")
        if cap is None and r.get("max_position_pct") is not None:
            eq = float(equity() if callable(equity) else equity or 0)
            cap = eq * float(r["max_position_pct"]) / 100
        if cap is not None and after > cap:
            return f"{tag}: {sym} would be ${after:,.0f}, over its cap ${cap:,.0f}"
    return None


# ---------------- the Fox, on the user's command (applied at once) ----------------

def _write_cfg(c: dict, path: str, old, new, by: str, words: str, via: str) -> None:
    game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    with (game.STATE / "config_changes.jsonl").open("a") as fh:
        fh.write(json.dumps({"ts": _now(), "by": f"{by} (on the user's command)", "via": via, "path": path,
                             "old": old, "new": new, "user_words": words}, ensure_ascii=False) + "\n")
    try:
        game.sync()
    except Exception:
        pass


def _node(c: dict, path: str):
    ks = path.split(".")
    node = c
    for k in ks[:-1]:
        node = node.setdefault(k, {})
    return node, ks[-1]


def fox_switch(spell: str, on: bool, words: str, by: str = "fox") -> dict:
    from dreadfox import command
    words = command.check(words)
    c = game.cfg()
    if spell in SPELLS:
        path, name = SPELLS[spell][3], SPELLS[spell][1]
    elif spell in _custom(c):
        path, name = f"custom_spells.{spell}.enabled", _custom(c)[spell]["name"]
    else:
        raise ValueError(f"no spell {spell} (spells: {', '.join(list(SPELLS) + list(_custom(c)))})")
    node, k = _node(c, path)
    old = node.get(k)
    node[k] = bool(on)
    _write_cfg(c, path, old, bool(on), by, words, "spells switch")
    game.append("spell_switched", spell=spell, on=bool(on), by=by, user_words=words)
    command.tell(f"✨ The Fox switched the spell {name} {'on' if on else 'off'} on your command.")
    return {"spell": spell, "name": name, "on": bool(on)}


def fox_set(spell: str, key: str, raw: str, words: str, by: str = "fox") -> dict:
    """Tune one number (or flag) of a built-in spell's settings section, on the user's command."""
    from dreadfox import command, settings
    if spell not in SPELLS:
        raise ValueError(f"set works on built-in spells ({', '.join(SPELLS)}); edit a custom one with `spells edit`")
    words = command.check(words)
    section = SPELLS[spell][3].rsplit(".", 1)[0]
    path = f"{section}.{key}"
    if key.startswith("_") or "." in key or path == SPELLS[spell][3]:
        raise ValueError("pick one of the spell's settings (its on/off switch is `spells switch`)")
    c = game.cfg()
    node, k = _node(c, path)
    if k not in node:
        raise ValueError(f"{section} has no setting {key} ({', '.join(x for x in node if not x.startswith('_'))})")
    old = node[k]
    if isinstance(old, (dict, list)):
        raise ValueError("change one value at a time")
    new = settings._coerce(old, raw)
    node[k] = new
    _write_cfg(c, path, old, new, by, words, "spells set")
    game.append("spell_tuned", spell=spell, path=path, old=old, new=new, by=by, user_words=words)
    command.tell(f"✨ The Fox set {SPELLS[spell][1]}'s {key} from {old} to {new} on your command.")
    return {"spell": spell, "path": path, "old": old, "new": new}


def fox_create(p: dict, words: str, by: str = "fox", sid: str | None = None) -> dict:
    from dreadfox import command
    words = command.check(words)
    r = validate_custom(p)
    c = game.cfg()
    cs = c.setdefault("custom_spells", {})
    if sid is None:
        if r["name"].lower() in {v[1].lower() for v in SPELLS.values()} | {x["name"].lower() for x in cs.values()}:
            raise ValueError(f"there is already a spell called {r['name']}")
        sid = "CS-" + uuid.uuid4().hex[:5]
        old = None
    else:
        if sid not in cs:
            raise ValueError(f"no custom spell {sid}")
        old = cs[sid]
        r["enabled"] = bool(p.get("enabled", old.get("enabled", True)))
    if r["kind"] == "script":                       # the code goes to its own file, pinned by its hash
        from dreadfox import spell_scripts
        r = {k: v for k, v in r.items() if k != "code"} | spell_scripts.save_code(sid, p["code"])
    cs[sid] = {**r, "by": by, "user_words": words, "at": _now()}
    _write_cfg(c, f"custom_spells.{sid}", old, cs[sid], by, words, "spells edit" if old else "spells create")
    game.append("spell_edited" if old else "spell_created", spell=sid, name=r["name"], by=by, user_words=words)
    command.tell(f"✨ The Fox {'changed' if old else 'cast'} the spell {r['icon']} {r['name']} ({sid}) on your "
                 f"command: {describe(r)} It's in Control → Spells.")
    return {"id": sid, **cs[sid]}


def md(c: dict | None = None) -> str:
    """For the Fox's prompt: which spells are on (code he cannot override)."""
    rows = listing(c)
    on = [f"{r['icon']} {r['name']}" for r in rows if r["on"]]
    off = [r["name"] for r in rows if not r["on"]]
    return ("Spells on (enforced by code, whatever you decide): " + ", ".join(on)
            + (f". Off: {', '.join(off)}." if off else "."))


# ---------------- suggestions: the Fox proposes, the user reviews, code makes it real ----------------
SUG = Path(__file__).resolve().parent / "spell_suggestions.json"
MAX_WAITING = 3                                           # no flood: at most this many waiting for review at once
SUG_FIELDS = {"name": 80, "when": 500, "does": 500, "applies_to": 300, "switch": 80, "why": 600}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_suggestions() -> dict:
    return json.loads(SUG.read_text()) if SUG.exists() else {"suggestions": []}


def _save_suggestions(d: dict) -> None:
    SUG.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")


def _find_sug(d: dict, sid: str) -> dict:
    for x in d["suggestions"]:
        if x["id"] == sid:
            return x
    raise ValueError(f"no spell suggestion {sid}")


def validate_suggestion(p: dict) -> dict:
    """A clean suggestion or ValueError with a readable reason."""
    if not isinstance(p, dict):
        raise ValueError("a spell suggestion is a JSON object")
    out = {}
    for k, n in SUG_FIELDS.items():
        v = str(p.get(k, "") or "").strip()
        if len(v) > n:
            raise ValueError(f"{k}: at most {n} characters")
        out[k] = v
    if len(out["name"]) < 3:
        raise ValueError("name: 3-80 characters")
    if not out["when"] or not out["does"]:
        raise ValueError("a spell needs 'when' (the condition the code watches for) and 'does' (what the code does "
                         "to orders by itself: refuse, place, cancel or move them)")
    kind = p.get("kind", "guard")
    if kind not in KINDS:
        raise ValueError(f"kind: one of {', '.join(KINDS)}")
    out["kind"] = kind
    if out["name"].lower() in {v[1].lower() for v in SPELLS.values()}:
        raise ValueError(f"there is already a spell called {out['name']}")
    src = p.get("source")
    if src == "memory":
        from dreadfox import skills
        ev = [str(x).strip() for x in p.get("evidence") or [] if str(x).strip()]
        if not ev:
            raise ValueError("a spell from memory must cite the memory ids it comes from (evidence)")
        missing = skills._memory_ids(ev)
        if missing:
            raise ValueError(f"not in your memory: {', '.join(missing)}")
        out.update(source="memory", evidence=ev)
    elif src == "user":
        words = str(p.get("user_words", "")).strip()
        if not words:
            raise ValueError("a spell from a conversation must quote the user's words (user_words)")
        out.update(source="user", user_words=words[:2000])
    else:
        raise ValueError('source must be "memory" or "user"')
    return out


def _tell(text: str) -> None:
    try:
        from dreadfox import chat
        chat.append("system", text, note=True)
    except Exception:
        pass


def suggest(p: dict, by: str = "fox") -> dict:
    d = load_suggestions()
    if sum(1 for x in d["suggestions"] if x["status"] == "waiting") >= MAX_WAITING:
        raise ValueError(f"{MAX_WAITING} spell suggestions already wait for the user's review: wait for those first")
    sg = {"id": "SUG-" + uuid.uuid4().hex[:5], **validate_suggestion(p), "status": "waiting", "by": by,
          "suggested_at": _now()}
    d["suggestions"].append(sg)
    _save_suggestions(d)
    _tell(f"✨ The Fox suggests a spell: “{sg['name']}” ({sg['id']}). Nothing is saved as a spell until you review "
          "it in Control → Spells.")
    return sg


def review(sid: str, what: str) -> dict:
    """The user's review: approve (to build), reject, or delete one from the list."""
    d = load_suggestions()
    sg = _find_sug(d, sid)
    if what in ("approve", "reject"):
        if sg["status"] != "waiting":
            raise ValueError(f"{sid} is {sg['status']}, not waiting for review")
        sg.update(status="approved" if what == "approve" else "rejected", reviewed_at=_now())
    elif what == "delete":
        d["suggestions"].remove(sg)
    else:
        raise ValueError(f"unknown review action {what}")
    _save_suggestions(d)
    return sg


def mark_built(sid: str, spell_id: str) -> dict:
    d = load_suggestions()
    sg = _find_sug(d, sid)
    if sg["status"] != "approved":
        raise ValueError(f"{sid} is {sg['status']}: only an approved suggestion can be built")
    if spell_id not in SPELLS:
        raise ValueError(f"no spell {spell_id} in spells.py yet: write its code first")
    sg.update(status="built", spell=spell_id, built_at=_now())
    _save_suggestions(d)
    return sg


def suggestions() -> list:
    order = {"waiting": 0, "approved": 1, "built": 2, "rejected": 3}
    return sorted(load_suggestions()["suggestions"], key=lambda x: (order.get(x["status"], 9), x.get("suggested_at", "")))


def main(argv):
    if not argv:
        for r in listing():
            print(f"{'ON ' if r['on'] else 'off'}  {r['icon']} {r['name']:24} ({r['kind']}, {r['path']})")
        return 0
    try:
        if argv[0] == "suggestions":
            rows = suggestions()
            if not rows:
                print("no spell suggestions")
            for x in rows:
                print(f"{x['status']:9} {x['id']}  {x['name']}  when: {x['when']}  does: {x['does']}")
        elif argv[0] == "suggest":
            print(json.dumps(suggest(json.loads(argv[1])), indent=1, ensure_ascii=False))
        elif argv[0] == "preview":
            from dreadfox import spell_rules
            try:
                import rh_individual.broker as broker
            except Exception:
                broker = None
            print(spell_rules.preview(json.loads(argv[1]), broker))
        elif argv[0] == "script-test":
            from dreadfox import spell_scripts
            try:
                import rh_individual.broker as broker
            except Exception:
                broker = None
            print(spell_scripts.test(json.loads(argv[1]), broker))
        elif argv[0] == "secrets":
            from dreadfox import spell_scripts
            names = spell_scripts.secret_names()
            print(("secrets you can give a script spell: " + ", ".join(names)) if names else
                  f"no secrets yet: the user adds them to {spell_scripts.SECRETS_F} as {{\"NAME\": \"value\"}}")
        elif argv[0] in ("switch", "set", "create", "edit"):
            from dreadfox import confirmations as cf
            if argv[0] == "switch":
                if argv[2] not in ("on", "off"):
                    raise ValueError("switch SPELL_ID on|off \"the user's words\"")
                it = cf.prepare("spell_switch", {"spell": argv[1], "on": argv[2] == "on"}, " ".join(argv[3:]))
            elif argv[0] == "set":
                it = cf.prepare("spell_set", {"spell": argv[1], "key": argv[2], "raw": argv[3]}, " ".join(argv[4:]))
            elif argv[0] == "create":
                it = cf.prepare("spell_create", {"p": json.loads(argv[1])}, " ".join(argv[2:]))
            elif argv[0] == "edit":
                it = cf.prepare("spell_edit", {"sid": argv[1], "p": json.loads(argv[2])}, " ".join(argv[3:]))
            print(f"prepared {it['id']}: {it['title']}. NOT applied yet: the user answers Yes or No on the card in "
                  "the chat. Tell them what it will do and that it waits for their Yes.")
        elif argv[0] == "built":
            print(json.dumps(mark_built(argv[1], argv[2]), indent=1, ensure_ascii=False))
        else:
            print(__doc__)
            return 2
    except (ValueError, KeyError, IndexError, json.JSONDecodeError) as e:
        print(f"error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
