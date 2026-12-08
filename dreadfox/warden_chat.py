"""Chat between the user and the Warden (the owl): talk strategy ideas, have him breed and backtest them.

Each user message starts one headless Warden session (`answer`, detached) with the recent conversation. His tools
are the workshop's lab (evolve / test, runs L-..., no quota, tonight's hunt untouched), the item library (read-only),
and `workshop propose`, which hands a lab run to the Fox as a blueprint when the user agrees. He never trades and
never switches items. Replies land in state/warden/chat/history.jsonl, which both apps poll.

  python -m dreadfox.warden_chat send "message"     (what the apps do)
  python -m dreadfox.warden_chat history
  python -m dreadfox.warden_chat prompt             (the prompt his next reply would get)
  python -m dreadfox.warden_chat answer             (the detached runner)
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from dreadfox import brain, game

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CHAT = game.STATE / "warden" / "chat"
HISTORY = CHAT / "history.jsonl"
BUSY = CHAT / "busy"
VIEW_FROM = CHAT / "view_from.json"                  # the apps' Clear: only the panes start later; the log stays
LOG_DIR = HERE / "logs"
INSTRUCTIONS = HERE / "WARDEN_CHAT.md"
CONTEXT_TURNS = 16
TIMEOUT = 20 * 60                                    # breeding takes a while; one reply may evolve a few times
WHO = {"user": "User", "warden": "Warden", "system": "System"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append(role: str, text: str) -> dict:
    CHAT.mkdir(parents=True, exist_ok=True)
    rec = {"ts": _now(), "role": role, "text": text}
    with HISTORY.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def history(n: int | None = None) -> list:
    if not HISTORY.exists():
        return []
    rows = []
    for line in HISTORY.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows[-n:] if n else rows


def view_from() -> str:
    try:
        return json.loads(VIEW_FROM.read_text()).get("ts", "")
    except (OSError, ValueError):
        return ""


def clear_view() -> str:
    """Clear the apps' panes: earlier messages stay in history.jsonl and in the Warden's context."""
    CHAT.mkdir(parents=True, exist_ok=True)
    ts = _now()
    VIEW_FROM.write_text(json.dumps({"ts": ts}))
    return ts


def show_all():
    VIEW_FROM.unlink(missing_ok=True)


def visible(n: int = 60) -> list:
    vf = view_from()
    return [h for h in history() if h.get("ts", "") > vf][-n:]


def hidden_count() -> int:
    vf = view_from()
    return sum(1 for h in history() if h.get("ts", "") <= vf) if vf else 0


def awaiting_reply() -> bool:
    for h in reversed(history()):
        if h["role"] == "system":
            continue
        return h["role"] == "user"
    return False


def busy() -> bool:
    if not BUSY.exists():
        return False
    try:
        Path(f"/proc/{int(BUSY.read_text().strip())}").stat()
        return True
    except (ValueError, OSError):
        BUSY.unlink(missing_ok=True)
        return False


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
        append("system", "The Warden is still answering the last message; he'll read this one next.")
        return rec
    CHAT.mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen([sys.executable, "-m", "dreadfox.warden_chat", "answer"], cwd=ROOT, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    BUSY.write_text(str(p.pid))
    return rec


# ---------------- his prompt ----------------

def _live() -> str:
    """What the Warden should know right now: his last hunt, the champions, his newest blueprints."""
    from dreadfox import gadgets, workshop
    out = ["## Right now (live; trust this over older chat messages)"]
    try:
        n = json.loads(gadgets.NOTES.read_text())
        out.append(f"- Your last hunt ({n.get('for_day', '?')}): {n.get('summary', '')}")
    except (OSError, ValueError):
        out.append("- Your last hunt: no notes yet")
    try:
        champs = gadgets.champions()
        out.append("- Champions (every other ticker runs on Fox Classic): " + ("; ".join(
            f"{s}: {c.get('title')} ({c.get('gid')})" for s, c in sorted(champs.items())) or "none yet"))
    except Exception as e:
        out.append(f"- Champions: unreadable ({e})")
    try:
        bps = sorted(workshop.blueprints(), key=lambda b: b.get("ts", ""))[-8:]
        out.append("- Your newest blueprints: " + ("; ".join(
            f"{b['id']} {b.get('title')} on {b['symbol']} ({b['status']}{', beats' if b.get('beats') else ''})"
            for b in bps) or "none"))
    except Exception:
        pass
    out.append(f"- Local time: {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')}")
    return "\n".join(out)


def build_prompt(local: bool = False) -> str:
    from dreadfox import skin, toolbox, warden_study
    text = INSTRUCTIONS.read_text().replace("{PERSONA}", skin.warden_persona(warden_study.PERSONA_BASE))
    text += skin.prompt_note("warden")
    lines = ["## Conversation (oldest first; reply to the last user message)"]
    for h in history(CONTEXT_TURNS):
        lines.append(f"**{WHO.get(h['role'], h['role'])}** ({h['ts'][:16].replace('T', ' ')} UTC): {h['text']}")
    p = f"{text}\n\n{_live()}\n\n" + "\n".join(lines) + toolbox.md("wardenchat", local=local)
    if local:
        p += brain.local_note()
    return p


# ---------------- the runner ----------------

def _log(msg: str):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (LOG_DIR / f"warden-chat-{datetime.now():%F}.log").open("a") as f:
        f.write(msg.rstrip() + "\n")


def _once() -> tuple[int, str]:
    env, args, _ = brain.resolve("warden", job="warden")
    provider = brain.choice("warden", job="warden")[0]["provider"]
    local = provider != "claude"
    env = {**brain.bridged(env, provider), "DREADFOX_WORKSHOP_SOURCE": "warden"}
    prompt = build_prompt(local=local)
    _log(f"=== {datetime.now():%F %T} warden chat brain={brain.describe('warden', job='warden')} ===")
    cmd = ["claude", "-p", "--output-format", "text", "--tools", "Bash", "--strict-mcp-config",
           "--allowedTools",
           "Bash(.venv/bin/python -m dreadfox.workshop briefing:*)", "Bash(.venv/bin/python -m dreadfox.workshop briefing)",
           "Bash(.venv/bin/python -m dreadfox.workshop families)", "Bash(.venv/bin/python -m dreadfox.workshop blocks)",
           "Bash(.venv/bin/python -m dreadfox.workshop chart:*)", "Bash(.venv/bin/python -m dreadfox.workshop identity:*)",
           "Bash(.venv/bin/python -m dreadfox.workshop evolve:*)", "Bash(.venv/bin/python -m dreadfox.workshop test:*)",
           "Bash(.venv/bin/python -m dreadfox.workshop blueprints:*)", "Bash(.venv/bin/python -m dreadfox.workshop blueprints)",
           "Bash(.venv/bin/python -m dreadfox.workshop blueprint:*)", "Bash(.venv/bin/python -m dreadfox.workshop propose:*)",
           "Bash(.venv/bin/python -m dreadfox.bars coverage:*)", "Bash(.venv/bin/python -m dreadfox.bars coverage)",
           "Bash(.venv/bin/python -m dreadfox.items catalog)", "Bash(.venv/bin/python -m dreadfox.items proven)",
           "Bash(.venv/bin/python -m dreadfox.items champions)", "Bash(.venv/bin/python -m dreadfox.items show:*)",
           "--disallowedTools", "Edit", "Write", *args]
    try:
        p = subprocess.run(cmd, env=brain.child_env(env), capture_output=True, text=True, timeout=TIMEOUT, cwd=ROOT,
                           input=prompt)         # on stdin: an argument is capped at 128 KB
    except subprocess.TimeoutExpired:
        return 124, ""
    except FileNotFoundError:
        return 127, "the claude command was not found"
    _log((p.stderr or "")[-2000:])
    return p.returncode, (p.stdout or "").strip()


def answer():
    """Answer the queued messages (up to 3 in a row), then exit. Runs detached from the apps."""
    CHAT.mkdir(parents=True, exist_ok=True)
    BUSY.write_text(str(os.getpid()))
    try:
        for _ in range(3):
            if not awaiting_reply():
                break
            from dreadfox import workshop
            turn = workshop._now()
            try:
                status, reply = _once()
                if (status != 0 or not reply) and brain.claude_failed("warden", reply, job="warden"):
                    _log("=== Claude unavailable: once more on the local backup ===")
                    status, reply = _once()
            except Exception as e:
                status, reply = 1, f"{type(e).__name__}: {e}"
            _log(f"{reply}\n--- exit {status}")
            if status != 0 or not reply:
                why = " (ran out of time)" if status == 124 else ""
                append("system", f"The Warden could not answer (exit {status}{why}); see dreadfox/logs/warden-chat-*.log")
                break
            append("warden", reply)
            try:                                       # the user's real-money rule, if the Warden didn't propose it
                for line in workshop.auto_handoff(turn):
                    append("system", f"🦉 {line}")
            except Exception as e:
                _log(f"auto handoff failed: {type(e).__name__}: {e}")
    finally:
        BUSY.unlink(missing_ok=True)


def main(argv):
    if argv[:1] == ["send"] and len(argv) > 1:
        send(" ".join(argv[1:]))
        return 0
    if argv[:1] == ["answer"]:
        answer()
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
