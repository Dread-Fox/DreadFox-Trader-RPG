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
  .venv/bin/python -m dreadfox.brain account [main|backup]   which Claude account pays for the brains (show/switch)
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
    out["claude_account"] = {"auto_switch": False, **(b.get("claude_account") or {})}
    return out


def local_url(provider: str, b: dict | None = None) -> str:
    b = b or cfg()
    return b["local"].get(f"{provider}_url", DEFAULT["local"][f"{provider}_url"]).rstrip("/")


# ---------------- which Claude account pays for the brains ----------------
# "main" is the usual Claude login (~/.claude, shared with the user's own Claude Code); "backup" is a second
# Claude account signed in only for the Fox, kept in its own config folder. Switching never logs anything out.
ACCOUNTS = {"main": "Main account (your usual Claude login, shared with your own Claude Code)",
            "backup": "Backup account (signed in only for the Fox)"}
ACCOUNT_DIRS = {"backup": os.path.expanduser("~/.config/dreadfox/claude-backup")}
ACCOUNT_F = game.STATE / "claude_account.json"
LIMIT_SIGNS = ("hit your", "usage limit", "out of usage", "spend limit", "credit balance", "rate limit",
               "rate_limit", "limit reached", "resets at")
SWITCH_BACK_EVERY_S = 1800


def account_state() -> dict:
    try:
        st = json.loads(ACCOUNT_F.read_text())
        return st if st.get("active") in ACCOUNTS else {"active": "main"}
    except (OSError, ValueError):
        return {"active": "main"}


def account_env(name: str | None = None) -> dict:
    """CLAUDE_CONFIG_DIR for an account ({} = the main login in ~/.claude). The folder holds a login token:
    readable by the user only."""
    d = ACCOUNT_DIRS.get(name or active_account())
    if not d:
        return {}
    os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return {"CLAUDE_CONFIG_DIR": d}


def active_account(probe: bool = True) -> str:
    """The account the brains use now. After an automatic switch to the backup, the main account is probed every
    SWITCH_BACK_EVERY_S and taken back as soon as it answers again."""
    import time
    st = account_state()
    if probe and st["active"] == "backup" and st.get("by") == "auto" \
            and time.time() - float(st.get("last_probe", 0)) > SWITCH_BACK_EVERY_S:
        st["last_probe"] = time.time()
        ACCOUNT_F.write_text(json.dumps(st))
        ok, _ = _probe_claude(account="main")
        if ok:
            set_account("main", by="auto", why="the main account has usage again")
            return "main"
    return st["active"]


def set_account(name: str, by: str = "user", why: str = "") -> dict:
    if name not in ACCOUNTS:
        raise ValueError(f"unknown account {name!r} (main or backup)")
    import time
    prev = account_state()["active"]
    st = {"active": name, "by": by, "at": game_now(), "why": why[:200], "last_probe": time.time()}
    ACCOUNT_F.write_text(json.dumps(st))
    if claude_status().get("down"):                    # a fresh account: try Claude again, not the local backup
        STATUS_F.write_text(json.dumps({"down": False, "back_since": game_now(), "via": f"switch to {name}"}))
    if name != prev:
        who = "automatically" if by == "auto" else "by you"
        _note_chat(f"🧠 The Fox's brains now use the {name} Claude account (switched {who}"
                   + (f": {why}" if why else "") + ").")
    return st


def account_status(name: str, timeout: int = 30) -> dict:
    """{logged_in, email, plan, expires, method} of one account, from `claude auth status`."""
    if name not in ACCOUNTS:
        raise ValueError(f"unknown account {name!r}")
    try:
        p = subprocess.run(["claude", "auth", "status"], env=child_env(account_env(name)), capture_output=True,
                           text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        d = json.loads(p.stdout or "{}")
    except Exception as e:
        return {"account": name, "logged_in": False, "error": f"{type(e).__name__}: {e}"[:200]}
    return {"account": name, "logged_in": bool(d.get("loggedIn")), "email": d.get("email"),
            "plan": d.get("planTier") or d.get("subscriptionType"), "expires": d.get("loginExpiresAt"),
            "method": d.get("authMethod")}


def logout(name: str) -> str:
    p = subprocess.run(["claude", "auth", "logout"], env=child_env(account_env(name)), capture_output=True,
                       text=True, timeout=60, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[:300] or f"exit {p.returncode}")
    return f"logged out of the {name} account"


LOGINS: dict = {}


def login_start(name: str, open_browser: bool = True) -> dict:
    """Start `claude auth login` for an account in a pseudo-terminal. Returns {id, url}: open the url, sign in,
    and (if Claude shows a code instead of finishing by itself) send it with login_code(id, code)."""
    import pty
    import re
    import threading
    import time
    import uuid
    if name not in ACCOUNTS:
        raise ValueError(f"unknown account {name!r}")
    if ACCOUNT_DIRS.get(name):
        os.makedirs(ACCOUNT_DIRS[name], mode=0o700, exist_ok=True)
    env = child_env(account_env(name))
    if not open_browser:
        env["BROWSER"] = "true"                          # don't pop a tab on this PC; the link is shown instead
    pid, fd = pty.fork()
    if pid == 0:                                         # the child: claude's own sign-in
        os.chdir(os.path.expanduser("~"))
        os.execvpe("claude", ["claude", "auth", "login", "--claudeai"], env)
    lid = uuid.uuid4().hex[:8]
    rec = {"id": lid, "account": name, "state": "starting", "url": None, "output": "", "pid": pid, "fd": fd,
           "started": time.time()}
    LOGINS[lid] = rec

    def reader():
        import select
        while True:
            try:
                r, _, _ = select.select([fd], [], [], 1)
                if r:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        break
                    txt = re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]", "",
                                 chunk.decode(errors="replace"))
                    rec["output"] = (rec["output"] + txt)[-4000:]
                    m = re.search(r"https://claude\.ai/oauth/authorize\S+", rec["output"])
                    if m and not rec["url"]:
                        rec["url"], rec["state"] = m.group(0).rstrip(".,)"), "waiting"
            except OSError:
                break
            try:
                done, status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                break
            if done:
                break
            if time.time() - rec["started"] > 900:      # 15 minutes to sign in
                os.kill(pid, 9)
                rec["state"] = "timed out"
                return
        try:
            _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            status = 0
        ok = account_status(name).get("logged_in")
        rec["state"] = "done" if ok else "failed"
        if ok:
            _note_chat(f"🧠 Signed in to the {name} Claude account for the Fox.")
            if claude_status().get("down"):            # Claude was marked down (e.g. main out of usage): try it now
                try:
                    _try_other_account(claude_status().get("reason", ""))
                except Exception:
                    pass
    threading.Thread(target=reader, daemon=True).start()
    for _ in range(100):                                 # wait up to ~10 s for the sign-in link
        if rec["url"] or rec["state"] not in ("starting",):
            break
        time.sleep(0.1)
    return {k: rec[k] for k in ("id", "account", "state", "url")}


def login_code(lid: str, code: str) -> dict:
    rec = LOGINS.get(lid)
    if not rec:
        raise ValueError("no sign-in in progress (start it again)")
    code = code.strip()
    if not code or len(code) > 400 or any(c in code for c in "\r\n\x00"):
        raise ValueError("paste just the code Claude showed you")
    os.write(rec["fd"], (code + "\r").encode())
    return login_poll(lid)


def login_poll(lid: str) -> dict:
    rec = LOGINS.get(lid)
    if not rec:
        return {"id": lid, "state": "unknown"}
    tail = rec["output"].strip().splitlines()[-1:] if rec["output"].strip() else []
    return {"id": lid, "account": rec["account"], "state": rec["state"], "url": rec["url"],
            "last_line": tail[0][:200] if tail else ""}


def _maybe_switch_account(text: str) -> bool:
    """Out of usage on the main account, auto-switch on, the backup signed in: move the brains to the backup."""
    if not (cfg().get("claude_account") or {}).get("auto_switch") or account_state()["active"] != "main":
        return False
    line = next((ln.strip() for ln in (text or "").splitlines() if any(x in ln.lower() for x in LIMIT_SIGNS)), "")
    if not line or not account_status("backup").get("logged_in"):
        return False
    set_account("backup", by="auto", why=f"the main account is out of usage ({line[:120]})")
    return True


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
        if _try_other_account(out or st.get("reason", "")):   # out of usage here, the other account answers
            return False
    return True


def _try_other_account(reason: str) -> bool:
    """Claude is marked down because the active account is out of usage: if auto-switch is on and the other account
    is signed in and answers, move the brains there (set_account clears the down mark). The backup may have been
    signed in only after the main account ran out, so this is checked on every probe, not just at the moment it ran
    out."""
    if not (cfg().get("claude_account") or {}).get("auto_switch"):
        return False
    if not any(x in (reason or "").lower() for x in LIMIT_SIGNS):
        return False                                   # an outage or a network error: another account won't help
    other = "backup" if account_state()["active"] == "main" else "main"
    if not account_status(other).get("logged_in"):
        return False
    ok, _ = _probe_claude(account=other)
    if not ok:
        return False
    line = next((ln.strip() for ln in reason.splitlines() if any(x in ln.lower() for x in LIMIT_SIGNS)), reason)
    set_account(other, by="auto", why=f"the {account_state()['active']} account is out of usage ({line[:120]})")
    return True


def _probe_claude(timeout=90, account: str | None = None) -> tuple[bool, str]:
    cmd = ["claude", "-p", "Reply with exactly: OK", "--output-format", "text", "--tools", "", "--strict-mcp-config",
           "--model", "haiku", *ISOLATION_ARGS]
    try:
        acct_env = account_env(account) if account else account_env(active_account(probe=False))
        p = subprocess.run(cmd, env=child_env(acct_env), capture_output=True, text=True, timeout=timeout,
                           cwd=game.STATE.parent.parent, stdin=subprocess.DEVNULL)
    except Exception as e:
        return False, str(e)
    out = (p.stdout or "") + (p.stderr or "")
    return p.returncode == 0 and bool(p.stdout.strip()) and not looks_like_claude_down(p.stdout), out[:200]


def claude_failed(role: str, text: str, job: str | None = None) -> bool:
    """After a failed session: was it Claude being unavailable, and does this role have a backup? Then mark Claude
    down (the next resolve() uses the backup) and return True (the caller retries once)."""
    if not looks_like_claude_down(text):
        return False
    c, _ = choice(role, job=job)
    if c["provider"] != "claude":
        return False                                   # it already ran on a local model
    if _maybe_switch_account(text):                    # out of usage: the backup Claude account first
        return True
    if not backup_for(job or role):
        return False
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
        env = account_env()                              # which Claude account pays (main = ~/.claude)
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
    if c["provider"] == "claude":
        s += f" account={account_state()['active']}"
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
    lines = [] if "CLAUDE_CONFIG_DIR" in env else ["unset CLAUDE_CONFIG_DIR"]
    lines += [f"export {k}={shlex.quote(v)}" for k, v in {**ISOLATION_ENV, **env}.items()]
    lines += ["unset CLAUDE_CODE_SESSION_ID CLAUDE_CODE_MESSAGING_SOCKET CLAUDE_CODE_MESSAGING_TOKEN "
              "CLAUDE_CODE_CHILD_SESSION CLAUDECODE"]
    lines.append("BRAIN_ARGS=(" + " ".join(shlex.quote(a) for a in args) + ")")
    lines.append(f"BRAIN_DESC={shlex.quote(desc)}")
    lines.append(f"BRAIN_LOCAL={'1' if 'ANTHROPIC_BASE_URL' in env else '0'}")
    return "\n".join(lines)


def local_note() -> str:
    return ("\n\n## Brain note (you run on a local model)\n"
            "- The Robinhood connector tools are not available: wherever the instructions name one, use the broker "
            "command the tool catalog lists for it (e.g. `.venv/bin/python -m rh_individual.broker account`).\n"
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
DENY_READ = ["~/.config/dreadfox/**", "~/.claude/projects/**/memory/**", "~/.claude/projects/**/*.jsonl", "~/.claude/*.json", "~/.claude.json",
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
    if "CLAUDE_CONFIG_DIR" not in (extra or {}):
        env.pop("CLAUDE_CONFIG_DIR", None)               # the main account lives in ~/.claude
    return {**env, **ISOLATION_ENV, **(extra or {})}


def ask(role: str, prompt: str, b: dict | None = None, timeout=600, _retry: bool = False) -> str:
    """One answer from a role's brain with NO tools and NO MCP servers (pets think, they never act).
    Raises RuntimeError on failure."""
    env, args, _ = resolve(role, b)
    env = bridged(env, choice(role, b)[0]["provider"])
    cmd = ["claude", "-p", "--output-format", "text", "--tools", "", "--strict-mcp-config", *args]
    try:                                           # the prompt goes on stdin: an argument is capped at 128 KB
        p = subprocess.run(cmd, env=child_env(env), capture_output=True, text=True, timeout=timeout,
                           cwd=game.STATE.parent.parent, input=prompt)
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
    if "ANTHROPIC_BASE_URL" in env:                  # local: is the server up and is the model there?
        c, _ = choice(role, b)
        try:
            have = list_models(c["provider"], url=env["ANTHROPIC_BASE_URL"])
        except Exception:
            return False, not_reachable_hint(c["provider"], env["ANTHROPIC_BASE_URL"])
        if have and env["ANTHROPIC_MODEL"] not in have:
            return False, f"{env['ANTHROPIC_MODEL']} is not loaded on {c['provider']} (it has: {', '.join(have[:6])})"
    if "ANTHROPIC_BASE_URL" in env:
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
        before = account_state()["active"]
        ok = claude_failed(argv[1], text, job)
        switched = account_state()["active"] != before
        print(("claude out of usage: retrying on the backup Claude account" if switched else
               "claude unavailable: retrying on the local backup") if ok else "no retry: not a Claude outage or usage limit (or no backup set)")
        return 0 if ok else 1
    elif argv and argv[0] == "forge-waits":            # exit 0: the forge should wait for Claude now
        return 0 if forge_waits_for_claude() else 1
    elif argv and argv[0] == "account":                 # account [main|backup] : show or switch
        if len(argv) > 1:
            print(json.dumps(set_account(argv[1], by="user", why=" ".join(argv[2:]))))
        else:
            print(json.dumps({"active": account_state(), **{n: account_status(n) for n in ACCOUNTS}}, indent=1))
    elif argv and argv[0] == "status":
        st = claude_status()
        print(json.dumps(st) if st else '{"down": false}')
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
