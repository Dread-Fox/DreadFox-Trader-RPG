"""The loop prompts must never ride on argv (Linux caps one argument at 128 KB: on 2026-12-03 every Fox run failed
with exit 126 'Argument list too long'), and the Warden's notes section must stay within its budget."""
import re
from pathlib import Path

from dreadfox import gadgets

HERE = Path(__file__).resolve().parent


def test_shell_runners_pass_the_prompt_on_stdin():
    for f in ("run_fox.sh", "chat_fox.sh"):
        src = (HERE / f).read_text()
        assert not re.search(r'claude -p "\$PROMPT"', src), f
        assert '<<<"$PROMPT"' in src, f


def test_python_runners_do_not_put_the_prompt_in_argv():
    for f in ("brain.py", "warden_chat.py", "warden_study.py"):
        src = (HERE / f).read_text()
        assert '"-p", prompt' not in src, f


def test_warden_notes_fit_their_budget():
    long = "- **Champions** (best): " + "; ".join(f"SYM{i} → G-{i:06d} Some Long Item Title" for i in range(500))
    owl = [f"- **T{i}**: " + "x" * 900 for i in range(60)]
    out = gadgets._fit_notes(["_intro_", long, *owl])
    assert len(out) <= gadgets.NOTES_BUDGET + 300
    assert "dreadfox.items champions" in out          # a cut list points to its full command
    assert "more lines cut for length" in out
    assert all(len(ln) <= gadgets.NOTES_LINE_CAP + 120 for ln in out.splitlines())


def test_short_notes_pass_unchanged():
    lines = ["_intro_", "- **Summary:** fine", "- **NVDA** (held): ok"]
    assert gadgets._fit_notes(lines) == "\n".join(lines)
