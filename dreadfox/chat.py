"""Chat between the user (widget chat box) and the Fox.

Each user message starts one headless Fox session (chat_fox.sh) with the recent conversation,
standing orders and pending setting proposals. Replies land in state/chat/history.jsonl, which
the widget polls.

  python -m dreadfox.chat send "message"     (what the widget does)
  python -m dreadfox.chat history
  python -m dreadfox.chat tell "message"     (a run leaves the user a note; it never waits for an answer)
"""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from dreadfox import game, settings

HERE = Path(__file__).resolve().parent
CHAT = game.STATE / "chat"
HISTORY = CHAT / "history.jsonl"
BUSY = CHAT / "busy"
RUNNER = HERE / "chat_fox.sh"
VIEW_FROM = CHAT / "view_from.json"                  # the app's Clear: only the panes start later; the log stays
CONTEXT_TURNS = 12


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append(role: str, text: str, note: bool = False) -> dict:
    """note=True: a message from a scheduled/event run (not a reply), so it doesn't answer the user."""
    CHAT.mkdir(parents=True, exist_ok=True)
    rec = {"ts": _now(), "role": role, "text": text, **({"note": True} if note else {})}
    with HISTORY.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def history(n: int | None = None) -> list:
    if not HISTORY.exists():
        return []
    rows = [json.loads(l) for l in HISTORY.read_text().splitlines() if l.strip()]
    return rows[-n:] if n else rows


def view_from() -> str:
    """ISO time the app's chat panes start from ("" = everything). Never affects history() or the Fox."""
    try:
        return json.loads(VIEW_FROM.read_text()).get("ts", "")
    except (OSError, ValueError):
        return ""


def clear_view() -> str:
    """Clear the app's chat panes: earlier messages stay in history.jsonl and in the Fox's context."""
    CHAT.mkdir(parents=True, exist_ok=True)
    ts = _now()
    VIEW_FROM.write_text(json.dumps({"ts": ts}))
    return ts


def show_all():
    VIEW_FROM.unlink(missing_ok=True)


def visible(n: int = 60) -> list:
    """The messages the app shows: those after the last Clear (the newest n)."""
    vf = view_from()
    return [h for h in history() if h.get("ts", "") > vf][-n:]


def hidden_count() -> int:
    vf = view_from()
    return sum(1 for h in history() if h.get("ts", "") <= vf) if vf else 0


def awaiting_reply() -> bool:
    """True when the user's latest message has no Fox reply yet (run notes don't count as replies)."""
    for h in reversed(history()):
        if h.get("note") or h["role"] == "system":
            continue
        return h["role"] == "user"
    return False


def busy() -> bool:
    if not BUSY.exists():
        return False
    try:
        pid = int(BUSY.read_text().strip())
        Path(f"/proc/{pid}").stat()
        return True
    except (ValueError, OSError):
        BUSY.unlink(missing_ok=True)
        return False


def build_prompt(c: dict | None = None) -> str:
    """The conversation section appended to FOX_CHAT.md for one reply."""
    lines = ["## Conversation (oldest first; reply to the last user message)"]
    for h in history(CONTEXT_TURNS):
        who = {"user": "User", "fox": "Fox", "system": "System", "warden": "Warden"}.get(h["role"], h["role"])
        lines.append(f"**{who}** ({h['ts'][:16].replace('T', ' ')} UTC): {h['text']}")
    so = settings.standing()
    lines.append("\n## Standing orders from the user")
    lines += [f"- {o['id']}: {o['order']}" for o in so] or ["- (none)"]
    pend = settings._read(settings.PENDING, [])
    lines.append("\n## Setting changes waiting for the user's Apply")
    lines += [f"- {p['id']}: {p['path']} {p['old']} -> {p['new']}" for p in pend] or ["- (none)"]
    return "\n".join(lines)


MAX_MESSAGE = 20000        # characters; a longer message is refused whole, never cut (both apps call send)


def send(text: str) -> dict:
    text = text.strip()
    if not text:
        raise ValueError("empty message")
    if len(text) > MAX_MESSAGE:
        raise ValueError(f"message too long ({len(text):,} characters; the most is {MAX_MESSAGE:,}). "
                         "Nothing was sent: split it into parts")
    rec = append("user", text)
    if busy():
        append("system", "The Fox is still answering the last message; he'll read this one next.")
        return rec
    p = subprocess.Popen([str(RUNNER)], cwd=HERE.parent, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    BUSY.write_text(str(p.pid))
    return rec


def main(argv):
    if argv[:1] == ["send"] and len(argv) > 1:
        send(" ".join(argv[1:]))
        return 0
    if argv[:1] == ["tell"] and len(argv) > 1:      # a run leaves the user a message; never waits for a reply
        append("fox", " ".join(argv[1:]), note=True)
        return 0
    if argv[:1] == ["warden"] and len(argv) > 1:    # the Warden's side of a debate / verdict
        append("warden", " ".join(argv[1:]), note=True)
        return 0
    if argv[:1] == ["history"]:
        for h in history():
            print(f"[{h['ts'][:16]}] {h['role']}: {h['text']}")
        return 0
    if argv[:1] == ["prompt"]:
        print(build_prompt())
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
