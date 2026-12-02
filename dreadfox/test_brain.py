"""Brain settings: Claude by default, local models never trade unless allowed, bad settings fall back."""
import json

import pytest

from dreadfox import brain, control_panel as cp, game


@pytest.fixture(autouse=True)
def _own_account_state(tmp_path, monkeypatch):
    """Tests never read or change the real 'which Claude account' state."""
    monkeypatch.setattr(brain, "ACCOUNT_F", tmp_path / "claude_account.json")
    monkeypatch.setattr(brain, "ACCOUNT_DIRS", {"backup": str(tmp_path / "claude-backup")})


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


def test_claude_outage_switches_to_the_local_backup_and_back(tmp_path, monkeypatch):
    from dreadfox import brain
    import time
    monkeypatch.setattr(brain, "STATUS_F", tmp_path / "brain_status.json")
    notes = []
    monkeypatch.setattr(brain, "_note_chat", notes.append)
    conf = {**brain.DEFAULT, "run": {**brain.DEFAULT["run"], "provider": "claude", "model": "opus"},
            "chat": {**brain.DEFAULT["chat"]},
            "backup": {"run": {"provider": "lmstudio", "model": "qwen-local"},
                       "forge": {"provider": "lmstudio", "model": "forge-local"},
                       "chat": {"provider": "", "model": ""}}}         # chat: no backup
    monkeypatch.setattr(brain, "cfg", lambda: conf)
    probes = {"ok": False}
    monkeypatch.setattr(brain, "_probe_claude", lambda timeout=90: (probes["ok"], ""))
    assert brain.choice("run")[0]["provider"] == "claude"
    assert not brain.claude_failed("run", "some tool error")            # not an outage: no switch
    assert not brain.claude_failed("chat", "You've hit your monthly spend limit")   # no backup for chat
    assert brain.claude_failed("run", "You've hit your monthly spend limit · raise it at ...")
    c, note = brain.choice("run")
    assert c["provider"] == "lmstudio" and c["model"] == "qwen-local" and "backup" in note
    assert brain.choice("run", job="forge")[0]["model"] == "forge-local"     # the forge has its own backup
    assert notes and "unavailable" in notes[0]
    st = brain.claude_status()
    st["last_probe"] = time.time() - 700                              # re-check due, Claude still down
    brain.STATUS_F.write_text(__import__("json").dumps(st))
    assert brain.choice("run")[0]["provider"] == "lmstudio"
    st = brain.claude_status(); st["last_probe"] = time.time() - 700
    brain.STATUS_F.write_text(__import__("json").dumps(st))
    probes["ok"] = True                                               # Claude is back
    assert brain.choice("run")[0]["provider"] == "claude" and "reachable again" in notes[-1]


def test_the_backup_claude_account_pays_when_chosen(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "_note_chat", lambda t: None)
    monkeypatch.setattr(brain, "STATUS_F", tmp_path / "brain_status.json")
    env, _, _ = brain.resolve("run", _b())
    assert env == {} and "unset CLAUDE_CONFIG_DIR" in brain.shell("run")      # main = ~/.claude
    brain.set_account("backup", by="user")
    env, args, _ = brain.resolve("run", _b())
    assert env == {"CLAUDE_CONFIG_DIR": str(tmp_path / "claude-backup")} and "--model" not in args
    sh = brain.shell("run")
    assert f"export CLAUDE_CONFIG_DIR={tmp_path / 'claude-backup'}" in sh and "BRAIN_LOCAL=0" in sh
    assert "unset CLAUDE_CONFIG_DIR" not in sh and "account=backup" in brain.describe("run", _b())
    assert brain.child_env(env)["CLAUDE_CONFIG_DIR"].endswith("claude-backup")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/somewhere/else")
    assert "CLAUDE_CONFIG_DIR" not in brain.child_env({})                       # main never inherits one
    env, _, _ = brain.resolve("chat", _b(chat__provider="lmstudio", chat__model="q"))
    assert "CLAUDE_CONFIG_DIR" not in env                                       # local models need no account
    import pytest as _p
    with _p.raises(ValueError):
        brain.set_account("third")
    assert "~/.config/dreadfox/**" in brain.DENY_READ                           # the Fox can't read the logins


def test_out_of_usage_moves_to_the_backup_account_first(tmp_path, monkeypatch):
    notes = []
    monkeypatch.setattr(brain, "_note_chat", notes.append)
    monkeypatch.setattr(brain, "STATUS_F", tmp_path / "brain_status.json")
    conf = {**json.loads(json.dumps(brain.DEFAULT)), "claude_account": {"auto_switch": False},
            "backup": {"run": {"provider": "lmstudio", "model": "q"}, "forge": {}, "chat": {}, "warden": {}}}
    monkeypatch.setattr(brain, "cfg", lambda: conf)
    signed = {"backup": True}
    monkeypatch.setattr(brain, "account_status", lambda n, timeout=30: {"logged_in": signed.get(n, True)})
    limit = "Claude AI usage limit reached|resets at 5pm"
    assert brain.claude_failed("run", limit) and brain.account_state()["active"] == "main"   # off: local backup
    assert brain.claude_status()["down"]
    brain.STATUS_F.unlink()
    conf["claude_account"]["auto_switch"] = True
    assert brain.claude_failed("chat", limit)                                   # no local backup needed for this
    assert brain.account_state()["active"] == "backup" and brain.account_state()["by"] == "auto"
    assert not brain.claude_status().get("down") and "backup Claude account" in notes[-1]
    assert brain.resolve("chat", _b())[0]["CLAUDE_CONFIG_DIR"].endswith("claude-backup")
    assert not brain._maybe_switch_account(limit)                               # already on the backup
    # the main account is re-checked every 30 minutes and taken back when it answers
    probes = []
    monkeypatch.setattr(brain, "_probe_claude", lambda timeout=90, account=None: probes.append(account) or (True, ""))
    st = brain.account_state(); st["last_probe"] = 0; brain.ACCOUNT_F.write_text(json.dumps(st))
    assert brain.active_account() == "main" and probes == ["main"]
    # a user's switch is never undone automatically
    brain.set_account("backup", by="user")
    st = brain.account_state(); st["last_probe"] = 0; brain.ACCOUNT_F.write_text(json.dumps(st))
    assert brain.active_account() == "backup" and probes == ["main"]
    # not signed in to the backup: no switch
    brain.set_account("main", by="user"); signed["backup"] = False
    assert not brain._maybe_switch_account(limit)


def test_a_backup_signed_in_after_main_ran_out_is_picked_up(tmp_path, monkeypatch):
    # main ran out while the backup was not signed in: Claude was marked down (local models). Once the backup is
    # signed in, the next probe moves the brains to it instead of waiting for main's usage to reset.
    monkeypatch.setattr(brain, "_note_chat", lambda t: None)
    monkeypatch.setattr(brain, "STATUS_F", tmp_path / "brain_status.json")
    conf = {**json.loads(json.dumps(brain.DEFAULT)), "claude_account": {"auto_switch": True},
            "backup": {"run": {}, "forge": {}, "chat": {}, "warden": {"provider": "lmstudio", "model": "q"}}}
    monkeypatch.setattr(brain, "cfg", lambda: conf)
    signed = {"backup": False}
    monkeypatch.setattr(brain, "account_status", lambda n, timeout=30: {"logged_in": signed.get(n, True)})
    limit = "You've hit your weekly limit · resets Dec 4, 9am"
    probes = []
    monkeypatch.setattr(brain, "_probe_claude",
                        lambda timeout=90, account=None: probes.append(account) or (account == "backup", limit))
    assert brain.claude_failed("warden", limit) and brain.claude_status()["down"]
    assert brain.choice("warden")[0]["provider"] == "lmstudio"
    st = brain.claude_status(); st["last_probe"] = 0; brain.STATUS_F.write_text(json.dumps(st))
    assert brain.claude_down()                                  # backup still not signed in: stays local
    signed["backup"] = True
    st = brain.claude_status(); st["last_probe"] = 0; brain.STATUS_F.write_text(json.dumps(st))
    assert not brain.claude_down() and brain.account_state()["active"] == "backup" and "backup" in probes
    assert brain.choice("warden")[0]["provider"] == "claude"
    # an outage (not usage) never moves accounts
    brain.set_account("main", by="user")
    assert not brain._try_other_account("API Error: 529 overloaded")
