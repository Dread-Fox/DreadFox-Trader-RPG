"""Changes the Fox prepared on the user's command, waiting for the user's Yes (the user's rule, 2026-12-09).

When the user tells the Fox in chat to create, edit or switch a skill or spell, he checks their words
(dreadfox/command.py) and validates the whole change, then queues it here. Both apps show it in the chat as a card
saying exactly what will change, with Yes and No buttons. Only Yes applies it; No drops it. Nothing changes before.

  .venv/bin/python -m dreadfox.confirmations              what waits for the user's Yes
"""
import json
import sys
import uuid
from datetime import datetime, timezone

from dreadfox import game

F = game.STATE / "chat" / "confirm.json"


def _read() -> list:
    try:
        return json.loads(F.read_text())
    except (OSError, ValueError):
        return []


def _write(rows: list) -> None:
    F.parent.mkdir(parents=True, exist_ok=True)
    F.write_text(json.dumps(rows, indent=1, ensure_ascii=False))


def pending() -> list:
    return _read()


def _lines(p: dict) -> str:
    out = []
    for k, label in (("rules", "Rules"), ("directions", "Directions"), ("augmentations", "Adjustments")):
        if p.get(k):
            out.append(f"{label}: " + " / ".join(p[k]))
    sc = p.get("scope") or {}
    where = [", ".join(sc[k]) for k in ("tickers", "sectors", "sessions") if sc.get(k)]
    out.append("Applies to: " + ("; ".join(where) if where else "everything"))
    return "\n".join(out)


def prepare(kind: str, args: dict, words: str) -> dict:
    """Check the user's words, validate the change fully and queue it for their Yes. Returns the queued card."""
    from dreadfox import command, skills, spells
    words = command.check(words)
    if kind == "skill_create":
        p = skills._commanded(args["p"], words)
        title, detail = f"🧠 Create the skill “{p['name']}”", _lines(p)
    elif kind == "skill_edit":
        old = skills._find(skills.load(), args["sid"])
        if old["status"] not in ("active", "off"):
            raise ValueError(f"{args['sid']} is {old['status']}: only an active or switched-off skill can be edited")
        p = skills._commanded(args["p"], words)
        title, detail = f"🧠 Change the skill “{old['name']}” ({args['sid']})", "New version:\n" + _lines(p)
    elif kind == "skill_switch":
        s = skills._find(skills.load(), args["sid"])
        if s["status"] not in ("active", "off"):
            raise ValueError(f"{args['sid']} is {s['status']}")
        title = f"🧠 Switch the skill “{s['name']}” {'ON' if args['on'] else 'OFF'}"
        detail = f"Its code switches too ({s['backed_by']})." if s.get("backed_by") else "Its instructions only."
    elif kind == "spell_switch":
        rows = {r["id"]: r for r in spells.listing()}
        if args["spell"] not in rows:
            raise ValueError(f"no spell {args['spell']} (spells: {', '.join(rows)})")
        r = rows[args["spell"]]
        title = f"✨ Switch the spell {r['icon']} {r['name']} {'ON' if args['on'] else 'OFF'}"
        detail = r["desc"]
    elif kind == "spell_set":
        sp, key = args["spell"], args["key"]
        if sp not in spells.SPELLS:
            raise ValueError(f"set works on built-in spells ({', '.join(spells.SPELLS)}); edit a custom one instead")
        section = spells.SPELLS[sp][3].rsplit(".", 1)[0]
        path = f"{section}.{key}"
        node, k = spells._node(game.cfg(), path)
        if key.startswith("_") or "." in key or path == spells.SPELLS[sp][3] or k not in node \
                or isinstance(node[k], (dict, list)):
            raise ValueError(f"pick one value of the spell's settings: "
                             f"{', '.join(x for x in node if not x.startswith('_') and x != 'enabled')}")
        from dreadfox import settings
        new = settings._coerce(node[k], args["raw"])
        title = f"✨ {spells.SPELLS[sp][1]}: set {key} from {node[k]} to {new}"
        detail = spells.SPELLS[sp][4]
    elif kind in ("spell_create", "spell_edit"):
        r = spells.validate_custom(args["p"])
        cs = spells._custom()
        if kind == "spell_edit":
            if args["sid"] not in cs:
                raise ValueError(f"no custom spell {args['sid']}")
            title = f"✨ Change the spell {cs[args['sid']]['name']} ({args['sid']}) to {r['icon']} {r['name']}"
        else:
            if r["name"].lower() in {v[1].lower() for v in spells.SPELLS.values()} | {x["name"].lower() for x in cs.values()}:
                raise ValueError(f"there is already a spell called {r['name']}")
            title = f"✨ Cast a new {r['kind']} spell {r['icon']} {r['name']}"
        if r["kind"] == "script":
            from dreadfox import spell_scripts
            detail = spell_scripts.card_detail(r)
        else:
            detail = spells.describe(r) + (" The watcher checks it on every poll and places these orders by itself."
                                           if r["kind"] == "action" else
                                           " Enforced by the broker on every order (yours, the Fox's, items', trails).")
    else:
        raise ValueError(f"unknown change {kind}")
    item = {"id": "C-" + uuid.uuid4().hex[:6], "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind, "args": args, "words": words, "title": title, "detail": detail}
    _write(_read() + [item])
    command.tell(f"{title} — waiting for your Yes (the card below the chat).")
    return item


def _apply(item: dict):
    from dreadfox import command, skills, spells
    a, w = item["args"], item["words"]
    with command.confirmed():                          # the user's Yes is the command now (their words may be old)
        k = item["kind"]
        if k == "skill_create":
            return skills.create(a["p"], w)
        if k == "skill_edit":
            return skills.edit(a["sid"], a["p"], w)
        if k == "skill_switch":
            return skills.fox_switch(a["sid"], a["on"], w)
        if k == "spell_switch":
            return spells.fox_switch(a["spell"], a["on"], w)
        if k == "spell_set":
            return spells.fox_set(a["spell"], a["key"], a["raw"], w)
        if k == "spell_create":
            return spells.fox_create(a["p"], w)
        if k == "spell_edit":
            return spells.fox_create(a["p"], w, sid=a["sid"])
    raise ValueError(f"unknown change {item['kind']}")


def answer(cid: str, yes: bool) -> dict:
    """The user's Yes (apply now) or No (drop it)."""
    rows = _read()
    item = next((r for r in rows if r["id"] == cid), None)
    if not item:
        raise KeyError(f"no change {cid} waiting (already answered?)")
    from dreadfox import chat
    if yes:
        try:
            _apply(item)
        except Exception as e:
            _write([r for r in rows if r["id"] != cid])
            chat.append("system", f"⚠ Could not apply: {item['title']} ({e}).")
            raise
        chat.append("system", f"✅ Done (your Yes): {item['title']}.")
    else:
        chat.append("system", f"❌ Not applied (your No): {item['title']}.")
    _write([r for r in rows if r["id"] != cid])
    game.append("change_confirmed" if yes else "change_declined", change=cid, kind=item["kind"], title=item["title"])
    return item


def main(argv):
    for r in pending():
        print(f"{r['id']}  {r['title']}\n    {r['detail']}")
    if not pending():
        print("nothing waits for the user's Yes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
