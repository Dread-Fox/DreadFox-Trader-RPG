"""The user's command: what lets the Fox change skills and spells himself (the user's rule, 2026-12-09).

The Fox may create, edit, switch on and switch off skills and spells "on command": when the user told him to in chat.
Every such action quotes the user's words, and those words must really be in one of the user's recent chat messages
(the last RECENT user messages, sent within MAX_AGE_H hours). Without that the Fox can only propose, as before.
"""
import re
from datetime import datetime, timedelta, timezone

RECENT = 10
MAX_AGE_H = 24
MIN_LEN = 8


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[“”\"'‘’`]", "", str(s or ""))).strip().lower()


def check(words: str, now: datetime | None = None) -> str:
    """The quoted words, verified; ValueError when the user did not write them recently."""
    w = _norm(words)
    if len(w) < MIN_LEN:
        raise ValueError(f"quote the user's command (at least {MIN_LEN} characters of what they wrote in chat)")
    from dreadfox import chat
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(hours=MAX_AGE_H)).isoformat()
    mine = [h for h in chat.history() if h.get("role") == "user" and h.get("ts", "") >= since][-RECENT:]
    if not any(w in _norm(h.get("text", "")) for h in mine):
        raise ValueError("those words are not in the user's recent chat messages: this needs the user's own command "
                         "(quote them exactly), otherwise propose it instead")
    return str(words).strip()


def tell(text: str) -> None:
    try:
        from dreadfox import chat
        chat.append("system", text, note=True)
    except Exception:
        pass
