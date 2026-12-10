"""Skills: layers of instructions on the Fox's prompt before he decides (Control -> Skills).

A skill is judgement, not code. It never blocks an order by itself (that is what spells are for: spells.py), and it
does not trade on its own (that is what enchanted items are for). Before every trading loop and chat reply the active
skills are added to the Fox's prompt as a hierarchy, highest rank first:

  rules          must / must not
  directions     what to prefer, what to look for
  augmentations  adjustments to size, timing, stops, scoring

A higher-ranked skill wins over a lower one; inside a skill, rules beat directions beat augmentations. Spells and the
broker's guards are above every skill. A skill can be scoped to tickers, sectors and sessions.

Built-in skills (War Council, Dip Hunter): their numbers are computed by code (the trade plan's sector budgets and
dip signals), and their instructions are a skill like any other. Their switch also sets the setting the plan reads
("backed_by"), so a built-in skill that is off is not computed either. They cannot be deleted, only turned off.

Where they come from: the Fox proposes them, either from patterns/lessons in his memory (citing their ids) or from
what the user defined to him in chat (quoting the user's words). A proposed skill does nothing until the user presses
Confirm in Control -> Skills (desktop or browser).

On the user's command (the user's rule, 2026-12-09): when the user tells him to in chat, the Fox creates, edits,
switches on and switches off skills himself. Each such action quotes the user's words (dreadfox/command.py checks they
are really in the user's recent chat messages) and waits as a card in the chat until the user presses Yes. Only the user reorders or deletes.

  python -m dreadfox.skills list                         every skill (rank, status, scope)
  python -m dreadfox.skills show ID
  python -m dreadfox.skills propose '<json>'             the Fox drafts a new skill (waits for the user's Confirm)
  python -m dreadfox.skills revise ID '<json>'           a changed version of a skill (waits for Confirm too)
  python -m dreadfox.skills md [SESSION] [--chat]        the prompt section (active skills only)
ON THE USER'S COMMAND ("WORDS" = the user's words from chat, quoted exactly; each is prepared as a card in the chat
and applied only when the user presses Yes, dreadfox/confirmations.py):
  python -m dreadfox.skills create '<json>' "WORDS"      a new active skill (same JSON as propose, no source needed)
  python -m dreadfox.skills edit ID '<json>' "WORDS"     replace a skill's content now (keeps its rank and switch)
  python -m dreadfox.skills switch ID on|off "WORDS"     switch a skill (a built-in one switches its code too)

Proposal JSON: {"name": "...", "rules": [...], "directions": [...], "augmentations": [...],
  "scope": {"tickers": [...], "sectors": [...], "sessions": [...]},   (empty = everywhere)
  "source": "memory" | "user", "evidence": ["P-0001", ...] (memory) | "user_words": "..." (user), "why": "..."}
"""
import json
import re
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dreadfox import game

HERE = Path(__file__).resolve().parent
F = HERE / "skills.json"
LAYERS = (("rules", "Rules (must / must not)"), ("directions", "Directions (prefer, look for)"),
          ("augmentations", "Augmentations (adjust size, timing, stops)"))
MAX_ITEMS, MAX_LEN = 12, 400
TAG = re.compile(r"\[skills?:\s*([A-Za-z0-9_,\s-]+)\]")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _flag(c: dict, path: str) -> bool:
    for k in path.split("."):
        if not isinstance(c, dict) or k not in c:
            return True                                    # a missing switch means on (the code's default)
        c = c[k]
    return bool(c)


def load() -> dict:
    d = json.loads(F.read_text()) if F.exists() else {"skills": []}
    if any(s.get("backed_by") for s in d["skills"]):        # a built-in skill is on exactly when its code is
        c = game.cfg()
        for s in d["skills"]:
            if s.get("backed_by") and s["status"] in ("active", "off"):
                s["status"] = "active" if _flag(c, s["backed_by"]) else "off"
    return d


def save(d: dict) -> None:
    F.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")


def _find(d: dict, sid: str) -> dict:
    for s in d["skills"]:
        if s["id"] == sid:
            return s
    raise ValueError(f"no skill {sid}")


def ranked(d: dict | None = None, statuses=("active", "off", "proposed")) -> list:
    """Skills in order: active/off by rank, then proposals (newest last)."""
    d = d or load()
    live = sorted([s for s in d["skills"] if s["status"] in ("active", "off") and s["status"] in statuses],
                  key=lambda s: s.get("rank", 999))
    prop = [s for s in d["skills"] if s["status"] == "proposed" and "proposed" in statuses]
    return live + prop


def _renumber(d: dict) -> None:
    for i, s in enumerate(sorted([s for s in d["skills"] if s["status"] in ("active", "off")],
                                 key=lambda s: s.get("rank", 999)), 1):
        s["rank"] = i


def _memory_ids(ids: list) -> list:
    """The ids that do not exist in the Fox's memory."""
    try:
        db = sqlite3.connect(str(HERE / "memory.db"))
        have = {r[0] for r in db.execute(f"SELECT id FROM items WHERE id IN ({','.join('?' * len(ids))})", ids)}
    except sqlite3.Error:
        return []
    return [i for i in ids if i not in have]


def validate(p: dict) -> dict:
    """A clean proposal or ValueError with a readable reason."""
    if not isinstance(p, dict):
        raise ValueError("a skill is a JSON object")
    name = str(p.get("name", "")).strip()
    if not 3 <= len(name) <= 80:
        raise ValueError("name: 3-80 characters")
    out = {"name": name}
    for k, _ in LAYERS:
        items = p.get(k) or []
        if isinstance(items, str):
            items = [items]
        items = [str(x).strip() for x in items if str(x).strip()]
        if len(items) > MAX_ITEMS or any(len(x) > MAX_LEN for x in items):
            raise ValueError(f"{k}: at most {MAX_ITEMS} lines of at most {MAX_LEN} characters")
        out[k] = items
    if not any(out[k] for k, _ in LAYERS):
        raise ValueError("a skill needs at least one rule, direction or augmentation")
    sc = p.get("scope") or {}
    out["scope"] = {"tickers": sorted({str(t).upper() for t in sc.get("tickers") or []}),
                    "sectors": sorted({str(t) for t in sc.get("sectors") or []}),
                    "sessions": sorted({str(t).lower() for t in sc.get("sessions") or []})}
    src = p.get("source")
    if src == "memory":
        ev = [str(x).strip() for x in p.get("evidence") or [] if str(x).strip()]
        if not ev:
            raise ValueError("a skill from memory must cite the memory ids it comes from (evidence)")
        missing = _memory_ids(ev)
        if missing:
            raise ValueError(f"not in your memory: {', '.join(missing)}")
        out.update(source="memory", evidence=ev)
    elif src == "user":
        words = str(p.get("user_words", "")).strip()
        if not words:
            raise ValueError("a skill the user defined must quote the user's words (user_words)")
        out.update(source="user", user_words=words[:2000])
    else:
        raise ValueError('source must be "memory" or "user"')
    out["why"] = str(p.get("why", "")).strip()[:600]
    return out


def _tell(text: str) -> None:
    try:
        from dreadfox import chat
        chat.append("system", text, note=True)
    except Exception:
        pass


def propose(p: dict, by: str = "fox") -> dict:
    sk = {"id": "SK-" + uuid.uuid4().hex[:5], **validate(p), "status": "proposed", "by": by, "proposed_at": _now()}
    d = load()
    d["skills"].append(sk)
    save(d)
    _tell(f"🧠 The Fox proposes a skill: “{sk['name']}” ({sk['id']}). It does nothing until you Confirm it in "
          "Control → Skills.")
    return sk


def revise(sid: str, p: dict, by: str = "fox") -> dict:
    d = load()
    old = _find(d, sid)
    if old["status"] not in ("active", "off"):
        raise ValueError(f"{sid} is {old['status']}: only an active or switched-off skill can be revised")
    sk = {"id": "SK-" + uuid.uuid4().hex[:5], **validate(p), "status": "proposed", "by": by, "proposed_at": _now(),
          "revises": sid}
    d["skills"].append(sk)
    save(d)
    _tell(f"🧠 The Fox proposes a change to “{old['name']}” ({sid} → {sk['id']}). Confirm or reject it in "
          "Control → Skills.")
    return sk


# ---------------- the user's actions (the apps) ----------------

def confirm(sid: str) -> dict:
    d = load()
    s = _find(d, sid)
    if s["status"] != "proposed":
        raise ValueError(f"{sid} is not waiting for confirmation")
    old = None
    if s.get("revises"):
        old = next((x for x in d["skills"] if x["id"] == s["revises"]), None)
    if old and old["status"] in ("active", "off"):
        s["rank"] = old["rank"]
        for k in ("builtin", "backed_by"):                 # a revised built-in stays built-in
            if old.get(k):
                s[k] = old[k]
        old.update(status="replaced", replaced_by=sid, replaced_at=_now())
    else:
        s["rank"] = 1 + max([x.get("rank", 0) for x in d["skills"] if x["status"] in ("active", "off")] or [0])
    s.update(status="active", confirmed_at=_now())
    _renumber(d)
    save(d)
    game.append("skill_confirmed", skill=sid, name=s["name"], revises=s.get("revises"))
    return s


def reject(sid: str) -> dict:
    d = load()
    s = _find(d, sid)
    if s["status"] != "proposed":
        raise ValueError(f"{sid} is not waiting for confirmation")
    s.update(status="rejected", rejected_at=_now())
    save(d)
    return s


def _set_backing(path: str, on: bool, by: str = "user", via: str = "Control -> Skills") -> None:
    """A built-in skill's switch also switches the code that computes it (config.json, logged)."""
    c = game.cfg()
    node = c
    ks = path.split(".")
    for k in ks[:-1]:
        node = node.setdefault(k, {})
    if node.get(ks[-1]) == on:
        return
    node[ks[-1]] = on
    game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    with (game.STATE / "config_changes.jsonl").open("a") as fh:
        fh.write(json.dumps({"ts": _now(), "by": by, "via": via, "path": path, "new": on}) + "\n")


def switch(sid: str, on: bool, by: str = "user", via: str = "Control -> Skills") -> dict:
    d = load()
    s = _find(d, sid)
    if s["status"] not in ("active", "off"):
        raise ValueError(f"{sid} is {s['status']}")
    s["status"] = "active" if on else "off"
    if s.get("backed_by"):
        _set_backing(s["backed_by"], on, by, via)
    save(d)
    return s


# ---------------- the Fox, on the user's command (applied at once) ----------------

def _commanded(p: dict, words: str) -> dict:
    from dreadfox import command
    words = command.check(words)
    return {**validate({**p, "source": "user", "user_words": words}), "user_words": words}


def create(p: dict, words: str, by: str = "fox") -> dict:
    """A new skill, active at once, because the user told the Fox to (their words verified)."""
    from dreadfox import command
    d = load()
    sk = {"id": "SK-" + uuid.uuid4().hex[:5], **_commanded(p, words), "status": "active", "by": by,
          "on_command": True, "proposed_at": _now(), "confirmed_at": _now(),
          "rank": 1 + max([x.get("rank", 0) for x in d["skills"] if x["status"] in ("active", "off")] or [0])}
    d["skills"].append(sk)
    save(d)
    game.append("skill_created", skill=sk["id"], name=sk["name"], by=by, user_words=sk["user_words"])
    command.tell(f"🧠 The Fox created the skill “{sk['name']}” ({sk['id']}) on your command. It is active now; switch "
                 "it off or delete it in Control → Skills.")
    return sk


def edit(sid: str, p: dict, words: str, by: str = "fox") -> dict:
    """Replace a skill's content now, on the user's command: the new version takes the old one's rank and switch."""
    from dreadfox import command
    d = load()
    old = _find(d, sid)
    if old["status"] not in ("active", "off"):
        raise ValueError(f"{sid} is {old['status']}: only an active or switched-off skill can be edited")
    sk = {"id": "SK-" + uuid.uuid4().hex[:5], **_commanded(p, words), "status": old["status"], "by": by,
          "on_command": True, "proposed_at": _now(), "confirmed_at": _now(), "rank": old["rank"], "revises": sid}
    for k in ("builtin", "backed_by"):                     # an edited built-in stays built-in
        if old.get(k):
            sk[k] = old[k]
    old.update(status="replaced", replaced_by=sk["id"], replaced_at=_now())
    d["skills"].append(sk)
    save(d)
    game.append("skill_edited", skill=sk["id"], revises=sid, name=sk["name"], by=by, user_words=sk["user_words"])
    command.tell(f"🧠 The Fox edited the skill “{old['name']}” on your command ({sid} → {sk['id']}).")
    return sk


def fox_switch(sid: str, on: bool, words: str, by: str = "fox") -> dict:
    """Switch a skill on or off on the user's command (a built-in skill's code switch follows)."""
    from dreadfox import command
    words = command.check(words)
    s = switch(sid, on, by=f"{by} (on the user's command)", via="skills switch")
    game.append("skill_switched", skill=sid, name=s["name"], on=on, by=by, user_words=words)
    command.tell(f"🧠 The Fox switched the skill “{s['name']}” {'on' if on else 'off'} on your command.")
    return s


def backed_paths(d: dict | None = None) -> set:
    """Settings switched from Control -> Skills (built-in skills), not edited elsewhere."""
    return {s["backed_by"] for s in (d or load())["skills"] if s.get("backed_by")}


def move(sid: str, step: int) -> dict:
    """step -1 = up (higher precedence), +1 = down."""
    d = load()
    s = _find(d, sid)
    live = sorted([x for x in d["skills"] if x["status"] in ("active", "off")], key=lambda x: x["rank"])
    i = live.index(s)
    j = max(0, min(len(live) - 1, i + step))
    live[i], live[j] = live[j], live[i]
    for n, x in enumerate(live, 1):
        x["rank"] = n
    save(d)
    return s


def delete(sid: str) -> dict:
    d = load()
    s = _find(d, sid)
    if s.get("builtin"):
        raise ValueError(f"{s['name']} is a built-in skill: turn it off instead")
    s.update(status="deleted", deleted_at=_now())
    _renumber(d)
    save(d)
    return s


# ---------------- the prompt ----------------

def _scope_txt(sc: dict) -> str:
    parts = [", ".join(sc[k]) for k in ("tickers", "sectors", "sessions") if sc.get(k)]
    return "applies to: " + "; ".join(parts) if parts else "applies everywhere"


def md(session: str = "", chat: bool = False) -> str:
    act = [s for s in ranked(statuses=("active",))
           if chat or not s["scope"].get("sessions") or session in s["scope"]["sessions"]]
    head = "\n\n## Your skills (layers of judgement the user confirmed; highest rank first)\n"
    try:
        from dreadfox import spells
        spell_line = spells.md()
    except Exception:
        spell_line = ""
    if not act:
        return head + "_No skills are active._ " + spell_line + "\n"
    out = [head + "Apply them to every decision in this " + ("reply" if chat else "run") + ". A higher-ranked "
           "skill wins over a lower one; inside a skill, rules beat directions beat augmentations. Spells and the "
           "broker's guards are above every skill (code you cannot override). " + spell_line + " When a skill "
           "shapes an order, add its id to the order's reason, e.g. `\"buy the dip [skills: SK-1a2b3]\"`, so the "
           "journal records it; say in your report which skills you applied.\n"]
    for n, s in enumerate(act, 1):
        out.append(f"{n}. **{s['name']}** ({s['id']}, {_scope_txt(s['scope'])})")
        for k, label in LAYERS:
            if s.get(k):
                out.append(f"   - {label}:")
                out.extend(f"     - {x}" for x in s[k])
    return "\n".join(out) + "\n"


def tags(reason: str) -> list:
    """Skill ids tagged in an order's reason ("... [skills: SK-1a2b3, SK-9f]")."""
    out = []
    for m in TAG.finditer(reason or ""):
        out += [x.strip() for x in m.group(1).split(",") if x.strip()]
    return out


def main(argv):
    if not argv or argv[0] == "list":
        for s in ranked():
            print(f"{s.get('rank', '-')!s:>3} {s['status']:8} {s['id']}  {s['name']}  ({_scope_txt(s['scope'])})")
        return 0
    cmd = argv[0]
    try:
        if cmd == "show":
            print(json.dumps(_find(load(), argv[1]), indent=1, ensure_ascii=False))
        elif cmd == "propose":
            print(json.dumps(propose(json.loads(argv[1])), indent=1, ensure_ascii=False))
        elif cmd == "revise":
            print(json.dumps(revise(argv[1], json.loads(argv[2])), indent=1, ensure_ascii=False))
        elif cmd in ("create", "edit", "switch"):
            from dreadfox import confirmations as cf
            if cmd == "create":
                it = cf.prepare("skill_create", {"p": json.loads(argv[1])}, " ".join(argv[2:]))
            elif cmd == "edit":
                it = cf.prepare("skill_edit", {"sid": argv[1], "p": json.loads(argv[2])}, " ".join(argv[3:]))
            elif cmd == "switch":
                if argv[2] not in ("on", "off"):
                    raise ValueError("switch ID on|off \"the user's words\"")
                it = cf.prepare("skill_switch", {"sid": argv[1], "on": argv[2] == "on"}, " ".join(argv[3:]))
            print(f"prepared {it['id']}: {it['title']}. NOT applied yet: the user answers Yes or No on the card in "
                  "the chat. Tell them what it will do and that it waits for their Yes.")
        elif cmd == "md":
            print(md(next((a for a in argv[1:] if not a.startswith("--")), ""), chat="--chat" in argv))
        else:
            print(__doc__)
            return 2
    except (ValueError, KeyError, IndexError, json.JSONDecodeError) as e:
        print(f"error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
