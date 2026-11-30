"""Settings changes and standing orders.

The Fox CHANGES unlocked settings himself (`set`, logged with his reason, told to the user in chat,
undoable with `revert`). Locked settings (config locked_settings: exposure, loss limit, slots, Iron Purse,
leveraged exit, the Brain, ...) stay the user's: the Fox may only PROPOSE those, applied when the user
clicks Apply. Standing orders are the user's instructions that every later run reads.

  python -m dreadfox.settings get PATH                     show a setting (dotted path, e.g. exposure.max_total_invested_pct)
  python -m dreadfox.settings set PATH VALUE "WHY"         the Fox changes an UNLOCKED setting now (VALUE is JSON or text)
  python -m dreadfox.settings revert CHANGE_ID             undo a change made with `set`
  python -m dreadfox.settings changes                      the last changes (who, what, why)
  python -m dreadfox.settings propose PATH VALUE "WHY"     queue a change for the user's Apply/Reject (for locked settings)
  python -m dreadfox.settings pending                      list proposals waiting for the user
  python -m dreadfox.settings standing-add "ORDER"         record a standing order from the user
  python -m dreadfox.settings standing-remove ID
  python -m dreadfox.settings standing                     list standing orders
USER ONLY (the widget buttons call these):
  python -m dreadfox.settings apply ID | reject ID
"""
import json
import sys
import uuid
from datetime import datetime, timezone

from dreadfox import game

CHAT = game.STATE / "chat"
PENDING = CHAT / "pending.json"
STANDING = game.STATE / "standing_orders.json"
CHANGES = game.STATE / "config_changes.jsonl"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def _walk(d, path):
    keys = path.split(".")
    for k in keys[:-1]:
        d = d[int(k)] if isinstance(d, list) else d[k]
    return d, keys[-1]


def get(path):
    parent, k = _walk(game.cfg(), path)
    return parent[int(k)] if isinstance(parent, list) else parent[k]


def _coerce(old, raw):
    """Parse raw into the type of the existing value; refuse type changes."""
    try:
        val = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        val = raw
    if isinstance(old, bool):
        if isinstance(val, str) and val.lower() in ("true", "on", "yes", "false", "off", "no"):
            val = val.lower() in ("true", "on", "yes")
        if not isinstance(val, bool):
            raise ValueError(f"expected true/false, got {raw!r}")
    elif isinstance(old, (int, float)) and not isinstance(old, bool):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"expected a number, got {raw!r}")
        val = float(val) if isinstance(old, float) else (int(val) if float(val).is_integer() else float(val))
    elif isinstance(old, str):
        val = str(val)
    elif isinstance(old, list):
        if not isinstance(val, list):
            raise ValueError(f"expected a JSON list, got {raw!r}")
    elif old is None:
        pass
    elif isinstance(old, dict):
        raise ValueError("change one field at a time, not a whole section")
    return val


def propose(path, raw, why, by="fox (chat)"):
    old = get(path)                                    # KeyError if the setting doesn't exist
    new = _coerce(old, raw)
    if new == old:
        return {"status": "unchanged", "path": path, "value": old}
    locked = any(path == p or path.startswith(p + ".") or (p.startswith("levels[]") and path.startswith("levels"))
                 for p in game.cfg().get("locked_settings", {}).get("paths", []))
    item = {"id": "S-" + uuid.uuid4().hex[:6], "ts": _now(), "path": path, "old": old, "new": new,
            "why": why, "by": by, "locked": locked}
    pend = _read(PENDING, [])
    pend = [p for p in pend if p["path"] != path] + [item]   # newest proposal per setting wins
    _write(PENDING, pend)
    return {"status": "pending_user_apply", **item}


def is_locked(path: str) -> bool:
    return any(path == p or path.startswith(p + ".") or (p.startswith("levels[]") and path.startswith("levels"))
               for p in game.cfg().get("locked_settings", {}).get("paths", []))


def _write_setting(path, value):
    c = game.cfg()
    (game.STATE / "config.backup.json").write_text(json.dumps(c, indent=2))
    parent, k = _walk(c, path)
    if isinstance(parent, list):
        parent[int(k)] = value
    else:
        parent[k] = value
    game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    game.sync()


def set_direct(path, raw, why, by="fox"):
    """The Fox changes an unlocked setting himself. Locked ones raise (propose those instead)."""
    if path.split(".")[0].startswith("_"):
        raise ValueError("notes are not settings")
    if is_locked(path):
        raise ValueError(f"{path} is locked to the user: propose it instead (settings propose ...)")
    old = get(path)
    new = _coerce(old, raw)
    if new == old:
        return {"status": "unchanged", "path": path, "value": old}
    _write_setting(path, new)
    rec = {"id": "C-" + uuid.uuid4().hex[:6], "ts": _now(), "by": by, "via": "set", "path": path, "old": old,
           "new": new, "why": why}
    with CHANGES.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    from dreadfox import chat
    chat.append("system", f"⚙ The Fox changed {path}: {json.dumps(old)} → {json.dumps(new)} ({why}). "
                          f"Undo: settings revert {rec['id']}", note=True)
    return {"status": "changed", **rec}


def changes(n: int = 20) -> list:
    if not CHANGES.exists():
        return []
    out = []
    for l in CHANGES.read_text().splitlines()[-n:]:
        try:
            out.append(json.loads(l))
        except ValueError:
            pass
    return out


def revert(cid, by="user"):
    rec = next((r for r in changes(500) if r.get("id") == cid), None)
    if not rec:
        raise KeyError(f"no change {cid}")
    if get(rec["path"]) != rec["new"]:
        raise ValueError(f"{rec['path']} has changed again since {cid}; revert the later change first")
    _write_setting(rec["path"], rec["old"])
    back = {"id": "C-" + uuid.uuid4().hex[:6], "ts": _now(), "by": by, "via": "revert", "path": rec["path"],
            "old": rec["new"], "new": rec["old"], "why": f"revert {cid}"}
    with CHANGES.open("a") as f:
        f.write(json.dumps(back, ensure_ascii=False) + "\n")
    return back


def apply(pid):
    pend = _read(PENDING, [])
    item = next((p for p in pend if p["id"] == pid), None)
    if not item:
        raise KeyError(f"no pending change {pid}")
    c = game.cfg()
    (game.STATE / "config.backup.json").write_text(json.dumps(c, indent=2))
    parent, k = _walk(c, item["path"])
    if isinstance(parent, list):
        parent[int(k)] = item["new"]
    else:
        parent[k] = item["new"]
    game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    with CHANGES.open("a") as f:
        f.write(json.dumps({"ts": _now(), "by": "user", "via": "chat Apply", "path": item["path"],
                            "old": item["old"], "new": item["new"], "why": item["why"]}) + "\n")
    _write(PENDING, [p for p in pend if p["id"] != pid])
    game.sync()
    return item


def reject(pid):
    pend = _read(PENDING, [])
    _write(PENDING, [p for p in pend if p["id"] != pid])
    return pid


def warden_md() -> str:
    """The Warden's settings as instructions for the run prompt."""
    w = game.cfg().get("warden", {})
    if not w.get("enabled", True):
        return "- The Warden is **off**: skip the debate; trade every candidate the plan lists (guards still apply)."
    grounds = [f"earnings within {w.get('earnings_blackout_trading_days', 3)} trading days"]
    if w.get("veto_structural_news", True):
        grounds.append("a structural news event (fraud, bankruptcy risk, guidance collapse)")
    st = w.get("strictness", "standard")
    if st in ("standard", "strict"):
        if w.get("veto_doctrine", True):
            grounds.append("a doctrine rule")
        if w.get("veto_memory_lessons", True):
            grounds.append("a memory lesson with cited evidence that this setup fails")
    if st == "strict":
        grounds.append("any other concrete red flag he can cite with data (gap-and-fade, thin volume, sector shock)")
    reviews = ["new entries (`candidate`)"]
    if w.get("review_tide_harvest", True):
        reviews.append("Tide Harvest buys (`harvest_buy`)")
    if w.get("review_war_council_sells", True):
        reviews.append("War Council trims/rotations")
    return (f"- Strictness: **{st}**. The Warden reviews: {', '.join(reviews)}.\n"
            f"- He may veto only for: {'; '.join(grounds)}.\n"
            "- Anything not listed above is not a reason to veto.")


def standing_add(text):
    s = _read(STANDING, [])
    item = {"id": "O-" + uuid.uuid4().hex[:6], "ts": _now(), "order": text.strip()}
    s.append(item)
    _write(STANDING, s)
    return item


def standing_remove(oid):
    s = _read(STANDING, [])
    _write(STANDING, [x for x in s if x["id"] != oid])
    return oid


def standing():
    return _read(STANDING, [])


def main(argv):
    if not argv:
        print(__doc__)
        return 1
    cmd, a = argv[0], argv[1:]
    try:
        if cmd == "get":
            print(json.dumps(get(a[0]), indent=2, ensure_ascii=False))
        elif cmd == "set":
            print(json.dumps(set_direct(a[0], a[1], " ".join(a[2:]) or "(no reason given)"), ensure_ascii=False))
        elif cmd == "revert":
            print(json.dumps(revert(a[0], by="fox" if not sys.stdin.isatty() else "user"), ensure_ascii=False))
        elif cmd == "changes":
            print("\n".join(f"{r.get('id', '-')} {r['ts']} {r['by']}: {r.get('path', '')} {json.dumps(r.get('old'))} → "
                            f"{json.dumps(r.get('new'))} ({r.get('why', r.get('via', ''))})" for r in changes()))
        elif cmd == "propose":
            print(json.dumps(propose(a[0], a[1], " ".join(a[2:]) or "(no reason given)"), ensure_ascii=False))
        elif cmd == "pending":
            print(json.dumps(_read(PENDING, []), indent=2, ensure_ascii=False))
        elif cmd == "apply":
            if not sys.stdin.isatty():                 # the widget's Apply button calls apply() directly
                print("apply is the user's button in the widget (or an interactive terminal)", file=sys.stderr)
                return 2
            print(json.dumps(apply(a[0]), ensure_ascii=False))
        elif cmd == "reject":
            print(reject(a[0]))
        elif cmd == "standing-add":
            print(json.dumps(standing_add(" ".join(a)), ensure_ascii=False))
        elif cmd == "standing-remove":
            print(standing_remove(a[0]))
        elif cmd == "warden-md":
            print(warden_md())
        elif cmd == "standing-md":
            print("\n".join(f"- {o['id']}: {o['order']}" for o in standing()) or "- (none)")
        elif cmd == "standing":
            print(json.dumps(standing(), indent=2, ensure_ascii=False))
        else:
            print(__doc__)
            return 1
    except (KeyError, IndexError, ValueError) as e:
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
