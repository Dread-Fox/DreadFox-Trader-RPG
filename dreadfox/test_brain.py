"""Brain settings: Claude by default, local models never trade unless allowed, bad settings fall back."""
import json

from dreadfox import brain, control_panel as cp, game


def _b(**over):
    b = json.loads(json.dumps(brain.DEFAULT))
    for k, v in over.items():
        sec, key = k.split("__")
        b[sec][key] = v
    return b


def test_default_is_plain_claude():
    env, args, note = brain.resolve("run", _b())
    assert env == {} and args == brain.ISOLATION_ARGS and note == ""


def test_claude_model_effort_fallback():
    env, args, _ = brain.resolve("chat", _b(chat__model="haiku", chat__effort="low", chat__fallback_model="sonnet"))
    assert env == {}
    assert args == ["--model", "haiku", "--fallback-model", "sonnet", "--effort", "low"] + brain.ISOLATION_ARGS


def test_local_chat_sets_base_url_and_model():
    env, args, _ = brain.resolve("chat", _b(chat__provider="lmstudio", chat__model="qwen3.8-27b"))
    assert env["ANTHROPIC_BASE_URL"] == "http://localhost:1234"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "qwen3.8-27b"
    assert args[:2] == ["--model", "qwen3.8-27b"]


def test_local_trading_needs_permission():
    b = _b(run__provider="ollama", run__model="llama")
    env, args, note = brain.resolve("run", b)
    assert env == {} and "--model" not in args and "not allowed" in note
    b["local"]["allow_trading_runs"] = True
    env, _, _ = brain.resolve("run", b)
    assert env["ANTHROPIC_BASE_URL"] == "http://localhost:11434"


def test_shell_never_breaks(monkeypatch):
    monkeypatch.setattr(brain, "cfg", lambda: _b(chat__provider="lmstudio", chat__model=""))
    out = brain.shell("chat")
    assert "BRAIN_ARGS=(--disable-slash-commands" in out and "BRAIN_LOCAL=0" in out and "error" in out
    assert "export CLAUDE_CODE_DISABLE_AUTO_MEMORY=1" in out and "export CLAUDE_CODE_DISABLE_CLAUDE_MDS=1" in out


def test_brain_is_locked_and_in_config():
    c = game.cfg()
    assert "brain" in c["locked_settings"]["paths"]
    assert all(cp.covered_elsewhere(p) for p in cp.config_leaves(c) if p.startswith("brain."))


def test_every_agent_is_isolated_from_project_memory(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent")
    env = brain.child_env({"X": "1"})
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1" and env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
    assert "CLAUDE_CODE_SESSION_ID" not in env and env["X"] == "1"
    for role in ("run", "chat", "warden"):
        assert brain.resolve(role, _b())[1][-3:] == brain.ISOLATION_ARGS


def test_agents_cannot_read_outside_the_project():
    import json, pathlib
    root = pathlib.Path(__file__).resolve().parent
    for f in ("run_fox.sh", "chat_fox.sh"):
        s = (root / f).read_text()
        assert '"Read"' not in s and '"Read(./**)"' in s, f        # never an unrestricted Read
    deny = json.loads(brain.ISOLATION_ARGS[-1])["permissions"]["deny"]
    for must in ("Read(~/.claude/projects/**/memory/**)", "Read(~/.claude/projects/**/*.jsonl)", "Read(~/h1/**)",
                 "Read(~/.ssh/**)"):
        assert must in deny
