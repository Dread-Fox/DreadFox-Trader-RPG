"""The Fox's brain: which model answers for each job, set in Control → Brain (config.json "brain").

Claude Code stays the harness (tools, allowlists, timeouts). This only chooses the model behind it:
  provider "claude"   your Claude login; model = an alias (fable/opus/sonnet/haiku, always the latest)
                      or a full id; "default" = whatever Claude Code would pick
  provider "lmstudio" / "ollama"   a local server that speaks the Anthropic API, via ANTHROPIC_BASE_URL.
                      claude.ai connectors (the Robinhood MCP tools) are OFF in that mode; orders still
                      go through rh_individual.broker. Trading runs on a local model need
                      brain.local.allow_trading_runs = true, otherwise they use Claude.

  .venv/bin/python -m dreadfox.brain shell <run|chat>   bash lines for run_fox.sh / chat_fox.sh
  .venv/bin/python -m dreadfox.brain models <claude|lmstudio|ollama>
  .venv/bin/python -m dreadfox.brain test <run|chat|warden>   one tiny prompt with the chosen brain
Pets (the Warden) think with ask(): no tools, no MCP servers; they never trade.
"""
import json
import os
import shlex
import subprocess
import sys
import urllib.request

from dreadfox import game

ROLES = {"run": "Trading runs", "chat": "Chat replies"}
PETS = {"warden": "The Warden (owl): nightly strategy studies"}      # light thinkers; they never trade
ALL_ROLES = {**ROLES, **PETS}
BACKUP_JOBS = {"run": "Trading loops", "forge": "Forge loop", "chat": "Chat", "warden": "The Owl (Warden)"}
PROVIDERS = ["claude", "lmstudio", "ollama"]
CLAUDE_MODELS = ["default", "fable", "opus", "sonnet", "haiku",
                 "claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
EFFORTS = ["default", "low", "medium", "high", "xhigh", "max"]
DEFAULT = {
    "run": {"provider": "claude", "model": "default", "effort": "default", "fallback_model": ""},
    "chat": {"provider": "claude", "model": "default", "effort": "default", "fallback_model": ""},
    "warden": {"provider": "claude", "model": "haiku", "effort": "low", "fallback_model": ""},
    "local": {"lmstudio_url": "http://localhost:1234", "ollama_url": "http://localhost:11434",
              "allow_trading_runs": False},
}


def cfg() -> dict:
    b = game.cfg().get("brain") or {}
    out = {k: {**v, **(b.get(k) or {})} for k, v in DEFAULT.items()}
    out["backup"] = {j: {"provider": "", "model": "", **((b.get("backup") or {}).get(j) or {})} for j in BACKUP_JOBS}
    return out


def local_url(provider: str, b: dict | None = None) -> str:
    b = b or cfg()
    return b["local"].get(f"{provider}_url", DEFAULT["local"][f"{provider}_url"]).rstrip("/")


# ---------------- local backup while Claude is unavailable ----------------
STATUS_F = game.STATE / "brain_status.json"
PROBE_EVERY_S = 600
DOWN_SIGNS = ("hit your", "usage limit", "spend limit", "rate limit", "rate_limit", "overloaded", "credit balance",
              "out of usage", "please run /login", "not logged in", "invalid api key", "authentication_error",
              "oauth token", "api error: 5", "could not resolve host", "connection error", "econnrefused",
              "service unavailable", "529")


def backup_for(job: str, b: dict | None = None) -> dict | None:
    """A job's local backup ({provider, model}) from the Backup section, or None when it has none.
    Jobs: run (trading loops), forge, chat, warden."""
    c = ((b or cfg()).get("backup") or {}).get(job) or {}
    prov, model = (c.get("provider") or "").strip(), (c.get("model") or "").strip()
    return {"provider": prov, "model": model} if prov in ("lmstudio", "ollama") and model else None


def claude_status() -> dict:
    try:
        return json.loads(STATUS_F.read_text())
    except (OSError, ValueError):
        return {}


def _note_chat(text: str):
    try:
        from dreadfox import chat
        chat.append("system", text, note=True)
    except Exception:
        pass


def mark_claude_down(reason: str):
    st = claude_status()
    if not st.get("down"):
        _note_chat(f"🧠 Claude is unavailable ({reason[:160]}). The Fox and the owl use their local backup models "
                   "until Claude answers again (checked every 10 minutes).")
    import time
    STATUS_F.write_text(json.dumps({"down": True, "since": st.get("since") if st.get("down") else game_now(),
                                    "reason": reason[:300], "last_probe": time.time()}))


def game_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def looks_like_claude_down(text: str) -> bool:
    t = (text or "").lower()
    return any(x in t for x in DOWN_SIGNS)


def claude_down(probe: bool = True) -> bool:
    """Is Claude marked unavailable? Every PROBE_EVERY_S a tiny prompt checks whether it is back."""
    import time
    st = claude_status()
    if not st.get("down"):
        return False
    if probe and time.time() - st.get("last_probe", 0) > PROBE_EVERY_S:
        st["last_probe"] = time.time()
        STATUS_F.write_text(json.dumps(st))
        ok, out = _probe_claude()
        if ok:
            STATUS_F.write_text(json.dumps({"down": False, "back_since": game_now()}))
            _note_chat("🧠 Claude is reachable again: the Fox and the owl are back on their Claude models.")
            return False
    return True


def _probe_claude(timeout=90) -> tuple[bool, str]:
    cmd = ["claude", "-p", "Reply with exactly: OK", "--output-format", "text", "--tools", "", "--strict-mcp-config",
           "--model", "haiku", *ISOLATION_ARGS]
    try:
        p = subprocess.run(cmd, env=child_env({}), capture_output=True, text=True, timeout=timeout,
                           cwd=game.STATE.parent.parent, stdin=subprocess.DEVNULL)
    except Exception as e:
        return False, str(e)
    out = (p.stdout or "") + (p.stderr or "")
    return p.returncode == 0 and bool(p.stdout.strip()) and not looks_like_claude_down(p.stdout), out[:200]


def claude_failed(role: str, text: str, job: str | None = None) -> bool:
    """After a failed session: was it Claude being unavailable, and does this role have a backup? Then mark Claude
    down (the next resolve() uses the backup) and return True (the caller retries once)."""
    if not looks_like_claude_down(text) or not backup_for(job or role):
        return False
    c, _ = choice(role, job=job)
    if c["provider"] != "claude":
        return False                                   # it already ran on a local model
    mark_claude_down(next((ln.strip() for ln in text.splitlines() if looks_like_claude_down(ln)), text.strip())[:200])
    return True


BACKUP_NOTE = "Claude unavailable: local backup"


def forge_waits_for_claude() -> bool:
    """The forge set to Claude while Claude is unavailable: it waits for Claude instead of running on the local
    backup (on 2026-11-30 the backup ran 40 minutes, timed out and left no report). The warden's hourly run
    starts it once Claude answers again."""
    return choice("run", job="forge")[1] == BACKUP_NOTE


def choice(role: str, b: dict | None = None, job: str | None = None) -> tuple[dict, str]:
    """The effective settings for a role, and a note when they were overridden for safety. job: which backup to
    use while Claude is unavailable (default: the role's own; the forge runs on the run role with job "forge")."""
    b = b or cfg()
    c = dict(b[role])
    note = ""
    bk = backup_for(job or role, b)
    if c["provider"] == "claude" and bk and claude_down():            # Claude unavailable: the local backup
        return ({**c, "provider": bk["provider"], "model": bk["model"], "effort": "default", "fallback_model": ""},
                BACKUP_NOTE)
    if c["provider"] not in PROVIDERS:
        note, c = f"unknown provider {c['provider']!r}; using Claude", {**c, "provider": "claude", "model": "default"}
    if role == "run" and c["provider"] != "claude" and not b["local"].get("allow_trading_runs"):
        note = f"local model ({c['provider']}) is not allowed for trading runs; using Claude"
        c = {**DEFAULT["run"], "effort": c.get("effort", "default")}
    return c, note


def local_context(provider: str, model: str, b: dict | None = None, default: int = 32000) -> int:
    """The context window the local model is actually loaded with (Claude Code assumes 1M for unknown models
    and would never compact)."""
    try:
        url = local_url(provider, b)
        if provider == "lmstudio":
            with urllib.request.urlopen(f"{url}/api/v0/models/{model}", timeout=3) as r:
                d = json.load(r)
            return int(d.get("loaded_context_length") or d.get("max_context_length") or default)
        req = urllib.request.Request(f"{url}/api/show", data=json.dumps({"model": model}).encode(),
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            d = json.load(r)
        ctx = [v for k, v in (d.get("model_info") or {}).items() if k.endswith("context_length")]
        return int(ctx[0]) if ctx else default
    except Exception:
        return default


def resolve(role: str, b: dict | None = None, job: str | None = None) -> tuple[dict, list, str]:
    """(environment variables, claude CLI arguments, note) for one role."""
    c, note = choice(role, b, job)
    env, args = {}, []
    model = (c.get("model") or "").strip()
    if c["provider"] == "claude":
        if model and model != "default":
            args += ["--model", model]
        fb = (c.get("fallback_model") or "").strip()
        if fb:
            args += ["--fallback-model", fb]
    else:
        if not model or model == "default":
            raise ValueError(f"pick a {c['provider']} model for {ALL_ROLES[role]} in Control → Brain")
        env = {"ANTHROPIC_BASE_URL": local_url(c["provider"], b), "ANTHROPIC_AUTH_TOKEN": c["provider"],
               "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(local_context(c["provider"], model, b)),
               "ANTHROPIC_MODEL": model, "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
               "ANTHROPIC_DEFAULT_SONNET_MODEL": model, "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
               "ANTHROPIC_SMALL_FAST_MODEL": model, "CLAUDE_CODE_SUBAGENT_MODEL": model,
               "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
        args += ["--model", model]
    eff = c.get("effort") or "default"
    if eff != "default":
        args += ["--effort", eff]
    return env, args + ISOLATION_ARGS, note


BRIDGE_PORTS = {"lmstudio": 1240, "ollama": 1242}


def bridged(env: dict, provider: str | None = None) -> dict:
    """Route a local provider through the bridge (dreadfox.lmproxy), which reshapes Claude Code's requests into
    what strict local chat templates accept. Starts the bridge if needed."""
    if not env or "ANTHROPIC_BASE_URL" not in env:
        return env
    from dreadfox import lmproxy
    port = BRIDGE_PORTS.get(provider or "", 1240)
    return {**env, "ANTHROPIC_BASE_URL": lmproxy.ensure(env["ANTHROPIC_BASE_URL"], port)}


def not_reachable_hint(provider: str, url: str) -> str:
    if provider == "lmstudio":
        return (f"LM Studio's API server is not running at {url} (a model can be loaded while the server is off). "
                "Start it: LM Studio → Developer → Start server, or `lms server start` (or the Start button here)")
    return f"Ollama is not running at {url}: start it with `ollama serve`"


def describe(role: str, b: dict | None = None, job: str | None = None) -> str:
    c, note = choice(role, b, job)
    s = f"{c['provider']}:{c.get('model') or 'default'}"
    if (c.get("effort") or "default") != "default":
        s += f" effort={c['effort']}"
    return s + (f" ({note})" if note else "")


def shell(role: str, job: str | None = None) -> str:
    """Bash for the run scripts: exports, BRAIN_ARGS=(...), BRAIN_DESC, BRAIN_LOCAL."""
    try:
        env, args, _ = resolve(role, job=job)
        env = bridged(env, choice(role, job=job)[0]["provider"])
        desc = describe(role, job=job)
    except Exception as e:                 # a broken brain setting must never stop the Fox: use Claude
        env, args, desc = {}, list(ISOLATION_ARGS), f"claude:default (brain setting error: {e})"
    lines = [f"export {k}={shlex.quote(v)}" for k, v in {**ISOLATION_ENV, **env}.items()]
    lines += ["unset CLAUDE_CODE_SESSION_ID CLAUDE_CODE_MESSAGING_SOCKET CLAUDE_CODE_MESSAGING_TOKEN "
              "CLAUDE_CODE_CHILD_SESSION CLAUDECODE"]
    lines.append("BRAIN_ARGS=(" + " ".join(shlex.quote(a) for a in args) + ")")
    lines.append(f"BRAIN_DESC={shlex.quote(desc)}")
    lines.append(f"BRAIN_LOCAL={'1' if env else '0'}")
    return "\n".join(lines)


def local_note() -> str:
    return ("\n\n## Brain note (you run on a local model)\n"
            "- The Robinhood connector tools are not available: read positions and prices with "
            "`.venv/bin/python -m rh_individual.broker positions` / `price SYM`.\n"
            "- Commands: copy them exactly as written in these instructions (`.venv/bin/python -m ...`). No variables, "
            "no absolute paths, no `&&`, no invented commands. If a command is refused, do NOT retry it: answer with "
            "what you have and say what you could not check. Keep it short: a few tool calls, then answer.\n")


def list_models(provider: str, timeout=4, url: str | None = None) -> list[str]:
    """Models a provider offers. Claude: the aliases and current ids. Local: asks the server."""
    if provider == "claude":
        return list(CLAUDE_MODELS)
    url = (url or local_url(provider)).rstrip("/")
    path = "/api/tags" if provider == "ollama" else "/v1/models"
    with urllib.request.urlopen(url + path, timeout=timeout) as r:
        data = json.load(r)
    if provider == "ollama":
        return [m["name"] for m in data.get("models", [])]
    return [m["id"] for m in data.get("data", [])]


_SESSION_VARS = ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "AI_AGENT")
# The Fox and the owl see ONLY their own instructions: no Claude Code project memory (the developer's notes
# about the user), no CLAUDE.md files, no installed skills or slash commands.
ISOLATION_ENV = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"}
# Files they may never read, whatever else is allowed (deny rules beat allow rules): the developer's notes and
# Claude Code's session transcripts and config, keys, and the user's other projects. Reading is also limited to
# the project folder by the scripts' allowlists (Read(./**), not a bare Read).
DENY_READ = ["~/.claude/projects/**/memory/**", "~/.claude/projects/**/*.jsonl", "~/.claude/*.json", "~/.claude.json",
             "~/.claude/CLAUDE.md", "~/.ssh/**", "~/.gnupg/**", "~/.config/rh_individual/**", "~/h1/**",
             "~/facility-desk/**", "~/engagements/**", "~/Documents/**", "~/Downloads/**", "~/Desktop/**"]
ISOLATION_ARGS = ["--disable-slash-commands", "--settings", json.dumps(
    {"autoMemoryEnabled": False, "permissions": {"deny": [f"Read({p})" for p in DENY_READ]}})]


def child_env(extra: dict | None = None) -> dict:
    """Environment for a fresh, independent claude process: never inherit a parent Claude Code session
    (its session id / messaging socket would attach the child to that conversation), and isolated from
    Claude Code's project memory and CLAUDE.md files."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_CODE_") and k not in _SESSION_VARS}
    local_bin = os.path.expanduser("~/.local/bin")       # where claude lives; missing from boot-time services' PATH
    path = env.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    if local_bin not in path.split(":"):
        env["PATH"] = f"{local_bin}:{path}"
    return {**env, **ISOLATION_ENV, **(extra or {})}


def ask(role: str, prompt: str, b: dict | None = None, timeout=600, _retry: bool = False) -> str:
    """One answer from a role's brain with NO tools and NO MCP servers (pets think, they never act).
    Raises RuntimeError on failure."""
    env, args, _ = resolve(role, b)
    env = bridged(env, choice(role, b)[0]["provider"])
    cmd = ["claude", "-p", prompt, "--output-format", "text", "--tools", "", "--strict-mcp-config", *args]
    try:
        p = subprocess.run(cmd, env=child_env(env), capture_output=True, text=True, timeout=timeout,
                           cwd=game.STATE.parent.parent, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise RuntimeError("the claude command was not found")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"no answer within {timeout}s")
    if (p.returncode != 0 or not p.stdout.strip() or looks_like_claude_down(p.stdout[:300])) \
            and claude_failed(role, (p.stdout or "") + (p.stderr or "")) and not _retry:
        return ask(role, prompt, b, timeout, _retry=True)            # once, on the local backup
    if p.returncode != 0 or not p.stdout.strip():
        raise RuntimeError(f"exit {p.returncode}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def test(role: str, b: dict | None = None, timeout=180) -> tuple[bool, str]:
    """Ask the chosen brain (saved, or the unsaved settings in b) for one word, with no tools."""
    try:
        env, args, _ = resolve(role, b)
    except ValueError as e:
        return False, str(e)
    if env:                                          # local: is the server up and is the model there?
        c, _ = choice(role, b)
        try:
            have = list_models(c["provider"], url=env["ANTHROPIC_BASE_URL"])
        except Exception:
            return False, not_reachable_hint(c["provider"], env["ANTHROPIC_BASE_URL"])
        if have and env["ANTHROPIC_MODEL"] not in have:
            return False, f"{env['ANTHROPIC_MODEL']} is not loaded on {c['provider']} (it has: {', '.join(have[:6])})"
    if env:
        env = bridged(env, choice(role, b)[0]["provider"])
    cmd = ["claude", "-p", "Reply with exactly: OK", "--output-format", "text", "--tools", "", "--strict-mcp-config", *args]
    try:
        p = subprocess.run(cmd, env=child_env(env), capture_output=True, text=True, timeout=timeout,
                           cwd=game.STATE.parent.parent, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return False, "the claude command was not found"
    except subprocess.TimeoutExpired:
        return False, f"no answer within {timeout}s"
    out = (p.stdout or p.stderr).strip()
    return p.returncode == 0 and bool(p.stdout.strip()), f"{describe(role, b)} → {out[:300]}"


def main(argv):
    if len(argv) >= 2 and argv[0] == "shell" and argv[1] in ROLES:
        print(shell(argv[1], argv[2] if len(argv) > 2 and argv[2] in BACKUP_JOBS else None))
    elif len(argv) >= 2 and argv[0] == "models":
        print("\n".join(list_models(argv[1])))
    elif len(argv) >= 2 and argv[0] == "test" and argv[1] in ALL_ROLES:
        ok, msg = test(argv[1])
        print(msg)
        return 0 if ok else 1
    elif argv and argv[0] == "local-note":
        print(local_note())
    elif len(argv) >= 2 and argv[0] == "claude-failed" and argv[1] in ALL_ROLES:
        job = argv[2] if len(argv) > 2 and argv[2] in BACKUP_JOBS else None   # claude-failed ROLE [JOB] FILE...
        files = argv[3:] if job else argv[2:]
        text = ""                                     # files to read (the session's own output) or stdin
        for f in files or ["-"]:
            try:
                text += sys.stdin.read() if f == "-" else open(f, errors="replace").read()[-4000:]
            except OSError:
                pass
        ok = claude_failed(argv[1], text, job)
        print("claude unavailable: retrying on the local backup" if ok else "not a Claude outage (or no backup)")
        return 0 if ok else 1
    elif argv and argv[0] == "forge-waits":            # exit 0: the forge should wait for Claude now
        return 0 if forge_waits_for_claude() else 1
    elif argv and argv[0] == "status":
        st = claude_status()
        print(json.dumps(st) if st else '{"down": false}')
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
