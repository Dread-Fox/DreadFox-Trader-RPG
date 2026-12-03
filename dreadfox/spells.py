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
KINDS = {"guard": "Guards (block, force or move orders)", "automation": "Automations (code trades by itself)"}


def _get(c: dict, path: str):
    d = c
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return True                                   # a missing switch means on (the code's default)
        d = d[k]
    return bool(d)


def is_on(spell: str, c: dict | None = None) -> bool:
    return _get(c or game.cfg(), SPELLS[spell][3])


def listing(c: dict | None = None) -> list:
    """Every spell with its switch's current value (for both apps and the Fox)."""
    c = c or game.cfg()
    return [{"id": k, "icon": v[0], "name": v[1], "kind": v[2], "path": v[3], "desc": v[4], "enforced_by": v[5],
             "on": _get(c, v[3])} for k, v in SPELLS.items()]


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
