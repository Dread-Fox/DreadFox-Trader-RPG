"""Script spells: tools the Fox writes in Python from the user's description, using any outside API (the user's rule,
2026-12-10: "always allow the fox to use external tools outside of the current project's API library to build
spells: script tools that can run and affect the account's overall trading or provide sharable information to other
tools and logical loops").

What keeps them safe enough to run on a real-money account:
  * the user's Yes covers the EXACT code: the card in the chat shows it in full, with the hosts it may reach, the
    secrets it gets and whether it may ask for orders; the saved file is pinned by its SHA-256 and a changed file
    never runs (an edit is a new card);
  * it runs in a bubblewrap sandbox: the home directory (Robinhood session, local.json, the app's state and
    config) does not exist in there, the environment is empty but for the secrets it declared, it reaches only its
    declared hosts (enforced in the sandbox's Python), with CPU, memory, file and time limits; no bwrap = it doesn't run;
  * it never trades by itself: it RETURNS order requests, which the app places through rh_individual.broker, i.e.
    every guard (kill switch, allowlist, wards, slots, sell scope, enchanted items' shares, custom guards) and the
    Oath of the Iron Purse, at most max_orders_per_day, regular hours only, and only if the user allowed orders;
  * what it publishes are FACTS (dreadfox/facts.py) under the key prefixes the user approved: data for rule spells
    ("fact" conditions), Tide Harvest (dividend:<SYM>), the Fox's loops and chat. Never instructions.

The spell:
  {"name": "...", "kind": "script", "code": "<python>", "every_min": 60, "hours": "market"|"always",
   "domains": ["api.example.com"], "secrets": ["EXAMPLE_KEY"], "publishes": ["dividend:"], "may_order": false,
   "max_orders_per_day": 3, "timeout_s": 30, "why": "..."}
The code defines run(ctx) -> dict. ctx: {"now", "phase", "spell", "holdings": {SYM: {qty, avg_cost, price}},
"account": {equity, cash, invested}, "universe": {SYM: {sector, item_type}}, "facts": {key: value},
"secrets": {NAME: value}}. It returns any of:
  {"facts": {key: value}, "ttl_min": 1440, "notes": ["told to the user in chat"], "wake": "why the Fox should look",
   "orders": [{"do": "sell"|"trail"|"stop"|"buy", "symbol": "SYM", ...the action spell's settings (pct, trail_pct,
              below_pct, dollars, pct_of_equity)..., "why": "..."}]}
print() goes to its log (stderr), not to the result. Python's standard library and the app's virtualenv packages
(requests, ...) are available; nothing of the app itself.

Secrets live OUTSIDE the project (the Fox can read the project, not this file): ~/.config/dreadfox/spell_secrets.json
{"NAME": "value"}, written by the user. `spells secrets` lists the names only.
"""
import ast
import hashlib
import json
import os
import re
import resource
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dreadfox import game

HERE = Path(__file__).resolve().parent
DIR = HERE / "spell_scripts"
STATE_F = game.STATE / "spell_scripts.json"
SECRETS_F = Path.home() / ".config" / "dreadfox" / "spell_secrets.json"
VENV = HERE.parent / ".venv"
HOST = re.compile(r"^(\*\.)?[a-z0-9]([a-z0-9\-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9\-]*[a-z0-9])?)+$")
SECRET = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")
MAX_CODE = 30000
MARK = "\x1e@@SPELL-RESULT@@"

BOOT = r'''
import io, json, os, socket, sys, ipaddress
allowed = [h for h in os.environ.get("SPELL_ALLOWED_HOSTS", "").split(",") if h]
def _ok(host):
    host = (host or "").lower().rstrip(".")
    return any(host == a or (a.startswith("*.") and host.endswith(a[1:])) for a in allowed)
_resolved = set()
_gai = socket.getaddrinfo
def getaddrinfo(host, *a, **k):
    h = host.decode() if isinstance(host, bytes) else str(host)
    if not _ok(h):
        raise PermissionError(f"spell sandbox: {h} is not one of this spell's approved hosts ({', '.join(allowed) or 'none'})")
    res = _gai(host, *a, **k)
    for r in res:
        _resolved.add(r[4][0])
    return res
socket.getaddrinfo = getaddrinfo
_connect = socket.socket.connect
def connect(self, addr):
    if self.family in (socket.AF_INET, socket.AF_INET6) and addr[0] not in _resolved:
        raise PermissionError(f"spell sandbox: connecting to {addr[0]} directly is not allowed (use an approved host name)")
    return _connect(self, addr)
socket.socket.connect = connect
_cex = socket.socket.connect_ex
def connect_ex(self, addr):
    if self.family in (socket.AF_INET, socket.AF_INET6) and addr[0] not in _resolved:
        raise PermissionError(f"spell sandbox: connecting to {addr[0]} directly is not allowed")
    return _cex(self, addr)
socket.socket.connect_ex = connect_ex
ctx = json.loads(sys.stdin.read())
real = sys.stdout
sys.stdout = sys.stderr
ns = {"__name__": "spell"}
code = open("/spell/main.py").read()
exec(compile(code, "spell.py", "exec"), ns)
out = ns["run"](ctx)
real.write("\x1e@@SPELL-RESULT@@" + json.dumps(out if out is not None else {}, default=str))
real.flush()
'''


# ---------------- validation ----------------

def _num(v, what, lo, hi, typ=float):
    try:
        v = typ(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number")
    if not lo <= v <= hi:
        raise ValueError(f"{what} must be between {lo} and {hi}")
    return v


def validate_script(p: dict) -> dict:
    from dreadfox import facts
    name = str(p.get("name", "")).strip()
    if not 3 <= len(name) <= 80:
        raise ValueError("name: 3-80 characters")
    code = p.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code: the script's Python source (it defines run(ctx))")
    if len(code) > MAX_CODE:
        raise ValueError(f"code: at most {MAX_CODE} characters")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ValueError(f"code does not compile: {e}")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
        raise ValueError("code must define run(ctx) at the top level")
    domains = sorted({str(d).strip().lower() for d in p.get("domains") or [] if str(d).strip()})
    for d in domains:
        if not HOST.match(d):
            raise ValueError(f"domains: {d!r} is not a host name (e.g. api.polygon.io or *.example.com)")
    if len(domains) > 10:
        raise ValueError("domains: at most 10")
    secrets = sorted({str(s).strip() for s in p.get("secrets") or [] if str(s).strip()})
    for s in secrets:
        if not SECRET.match(s):
            raise ValueError(f"secrets: {s!r}: UPPER_CASE names")
    if len(secrets) > 5:
        raise ValueError("secrets: at most 5")
    pubs = [str(x).strip() for x in p.get("publishes") or [] if str(x).strip()]
    for x in pubs:
        facts.check_key(x.rstrip(":") or "x")
    if len(pubs) > 5:
        raise ValueError("publishes: at most 5 key prefixes")
    may = bool(p.get("may_order", False))
    hours = p.get("hours", "market")
    if hours not in ("market", "always"):
        raise ValueError("hours: market (the watcher's active hours) or always")
    out = {"name": name, "kind": "script", "enabled": bool(p.get("enabled", True)), "code": code,
           "every_min": _num(p.get("every_min", 60), "every_min", 1, 10080, int), "hours": hours,
           "domains": domains, "secrets": secrets, "publishes": pubs, "may_order": may,
           "max_orders_per_day": _num(p.get("max_orders_per_day", 3), "max_orders_per_day", 1, 20, int),
           "timeout_s": _num(p.get("timeout_s", 30), "timeout_s", 5, 120, int),
           "why": str(p.get("why", "")).strip()[:600], "icon": str(p.get("icon") or "📜")[:4],
           "tickers": [], "sectors": []}
    return out


def describe(r: dict) -> str:
    lines = (r.get("code") or "").count("\n") + 1 if r.get("code") else r.get("lines", "?")
    what = []
    if r.get("publishes"):
        what.append("publishes facts under " + ", ".join(r["publishes"]))
    what.append(f"may ask for up to {r['max_orders_per_day']} orders a day (placed by the app through every guard "
                "and the Oath, regular hours only)" if r.get("may_order") else "never asks for orders")
    st = (_load().get(r.get("id", "")) or {}) if r.get("id") else {}
    last = ""
    if st.get("last_run"):
        last = (f" Last run {st['last_run'][:16]}: " + ("ok" if st.get("ok") else f"FAILED ({st.get('error', '')[:120]})"))
    return (f"A Python script ({lines} lines) run every {r['every_min']} min "
            f"({'the watcher’s active hours' if r['hours'] == 'market' else 'around the clock'}) in a sandbox; "
            f"reaches {', '.join(r['domains']) or 'no outside host'}"
            + (f"; gets the secrets {', '.join(r['secrets'])}" if r.get("secrets") else "")
            + "; " + "; ".join(what) + "." + last + (f" Why: {r['why']}" if r.get("why") else ""))


def card_detail(r: dict) -> str:
    """The Yes/No card: everything the Yes approves, the code in full."""
    return (describe(r) + "\nYour Yes approves exactly this code (a changed file never runs):\n"
            + "─" * 40 + "\n" + r["code"].rstrip() + "\n" + "─" * 40)


def sha(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def save_code(sid: str, code: str) -> dict:
    DIR.mkdir(exist_ok=True)
    (DIR / f"{sid}.py").write_text(code)
    return {"file": f"spell_scripts/{sid}.py", "sha256": sha(code), "lines": code.count("\n") + 1}


def code_of(sid: str, r: dict) -> str:
    """The approved code, or ValueError when the file is missing or changed since the user's Yes."""
    f = DIR / f"{sid}.py"
    if not f.exists():
        raise ValueError(f"{f.name} is missing")
    code = f.read_text()
    if sha(code) != r.get("sha256"):
        raise ValueError(f"{f.name} changed since your Yes (its SHA-256 differs): it will not run until a new Yes")
    return code


# ---------------- running ----------------

def secret_names() -> list:
    try:
        return sorted(json.loads(SECRETS_F.read_text()))
    except (OSError, ValueError):
        return []


def _secrets(names: list) -> dict:
    try:
        allv = json.loads(SECRETS_F.read_text())
    except (OSError, ValueError):
        allv = {}
    missing = [n for n in names if n not in allv]
    if missing:
        raise ValueError(f"missing secrets {', '.join(missing)}: add them to {SECRETS_F} (only you write that file)")
    return {n: str(allv[n]) for n in names}


def _limits(timeout_s: int):
    def f():
        resource.setrlimit(resource.RLIMIT_CPU, (timeout_s + 5, timeout_s + 10))
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
        resource.setrlimit(resource.RLIMIT_FSIZE, (50 << 20, 50 << 20))
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    return f


def sandbox_cmd(work: Path) -> list:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise RuntimeError("bubblewrap (bwrap) is not installed: script spells only run sandboxed")
    cmd = [bwrap, "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
           "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin", "--proc", "/proc", "--dev", "/dev",
           "--tmpfs", "/tmp", "--tmpfs", "/home", "--tmpfs", "/root", "--tmpfs", "/run"]
    for p in ("/etc/ssl", "/etc/ca-certificates", "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf",
              "/etc/localtime", "/etc/gai.conf", "/etc/protocols", "/etc/services"):
        if os.path.exists(p):
            cmd += ["--ro-bind", p, p]
    cmd += ["--ro-bind", str(VENV.resolve()), "/venv", "--ro-bind", str(work), "/spell", "--chdir", "/tmp",
            "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session", "--clearenv"]
    return cmd


def run_code(code: str, r: dict, ctx: dict, secrets: dict) -> dict:
    """Run the code once in the sandbox: {"ok", "result"?, "error"?, "log"} (log = its stderr, last 4000 chars)."""
    with tempfile.TemporaryDirectory(prefix="spell-") as td:
        work = Path(td)
        (work / "main.py").write_text(code)
        (work / "_boot.py").write_text(BOOT)
        env = {"PATH": "/venv/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8",
               "SPELL_ALLOWED_HOSTS": ",".join(r.get("domains") or [])}
        cmd = sandbox_cmd(work)
        for k, v in env.items():
            cmd += ["--setenv", k, v]
        cmd += ["/venv/bin/python", "-I", "/spell/_boot.py"]
        payload = json.dumps({**ctx, "secrets": secrets}, default=str)
        try:
            p = subprocess.run(cmd, input=payload, capture_output=True, text=True, timeout=r.get("timeout_s", 30),
                               preexec_fn=_limits(int(r.get("timeout_s", 30))))
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"timed out after {r.get('timeout_s', 30)} s", "log": ""}
        log = (p.stderr or "")
        for v in secrets.values():                       # never echo a secret into logs or chat
            if v and len(v) >= 4:
                log = log.replace(v, "***")
        log = log[-4000:]
        if MARK not in (p.stdout or ""):
            last = [x for x in log.strip().splitlines() if x.strip()][-1:] or [f"exit {p.returncode}"]
            return {"ok": False, "error": last[0][:300], "log": log}
        try:
            res = json.loads(p.stdout.rsplit(MARK, 1)[1])
        except ValueError as e:
            return {"ok": False, "error": f"result is not JSON: {e}", "log": log}
        if not isinstance(res, dict):
            return {"ok": False, "error": "run(ctx) must return a dict", "log": log}
        return {"ok": True, "result": res, "log": log}


def context(r: dict, sid: str, positions: dict, quotes: dict, now) -> dict:
    from dreadfox import facts, recipes
    c = game.cfg()
    try:
        from dreadfox import spell_rules
        a = spell_rules.account_now()
        acct = {"equity": round(a["equity"], 2), "cash": round(a["cash"], 2), "invested": round(a["invested"], 2)}
    except Exception:
        acct = {}
    hold = {s: {"qty": float(p.get("qty") or 0), "avg_cost": float(p.get("avg_cost") or 0),
                "price": (quotes.get(s) or {}).get("price")} for s, p in (positions or {}).items()}
    if not hold:                                       # off-hours: the latest account snapshot
        try:
            snap = json.loads((game.STATE / "account.json").read_text())
            hold = {p["symbol"]: {"qty": float(p["qty"]), "avg_cost": float(p.get("avg_cost") or 0),
                                  "price": float(p["price"])} for p in snap.get("positions", [])}
        except (OSError, ValueError, KeyError):
            pass
    uni = {s: {"sector": game.asset_info(s, c).get("sector"), "item_type": a_.get("item_type")}
           for s, a_ in c.get("assets", {}).items()}
    return {"now": now.isoformat(timespec="seconds"), "phase": recipes.phase_of(now),
            "spell": {"id": sid, "name": r["name"]}, "holdings": hold, "account": acct, "universe": uni,
            "facts": {k: v["value"] for k, v in facts.all_().items()}}


def check_result(res: dict, r: dict) -> dict:
    """The script's answer, validated: {facts, ttl_min, notes, wake, orders} (orders as action-spell actions)."""
    from dreadfox import facts, spell_rules
    out = {"facts": {}, "ttl_min": 1440.0, "notes": [], "wake": None, "orders": [], "rejected": []}
    fx = res.get("facts") or {}
    if not isinstance(fx, dict):
        raise ValueError("facts must be a dict {key: value}")
    if fx and not r.get("publishes"):
        raise ValueError("this spell may not publish facts (no approved prefixes)")
    for k, v in fx.items():
        facts.check_key(k, r.get("publishes") or [])
        out["facts"][k] = v
    if res.get("ttl_min") is not None:
        out["ttl_min"] = _num(res["ttl_min"], "ttl_min", 1, 43200)
    out["notes"] = [str(n)[:500] for n in (res.get("notes") or [])][:5]
    if res.get("wake"):
        out["wake"] = str(res["wake"])[:500]
    for o in (res.get("orders") or [])[:20]:
        if not r.get("may_order"):
            out["rejected"].append(("order", "this spell may not ask for orders"))
            continue
        try:
            sym = str(o.get("symbol", "")).upper().strip()
            if not re.match(r"^[A-Z.\-]{1,10}$", sym):
                raise ValueError("symbol")
            then = {k: v for k, v in o.items() if k not in ("symbol", "why")}
            act = spell_rules.validate({"name": r["name"], "kind": "action", "targets": "watchlist"
                                        if then.get("do") in ("buy", "alert") else "holdings",
                                        "when": [{"block": "time", "days": list(spell_rules.DAYS)}],
                                        "then": then})["then"]
            if act["do"] == "alert":
                raise ValueError("use notes or wake to tell, not an order")
            out["orders"].append({"symbol": sym, "then": act, "why": str(o.get("why", ""))[:200]})
        except ValueError as e:
            out["rejected"].append((str(o)[:120], str(e)))
    return out


def _load() -> dict:
    try:
        return json.loads(STATE_F.read_text())
    except (OSError, ValueError):
        return {}


def _save(st: dict):
    STATE_F.write_text(json.dumps(st, indent=1))


def script_spells(c: dict | None = None) -> dict:
    cs = (c or game.cfg()).get("custom_spells") or {}
    return {k: v for k, v in cs.items() if v.get("kind") == "script" and v.get("enabled", True)}


def tick(broker, positions: dict, quotes: dict, log=print, now=None, trading: bool = True) -> list:
    """Run every script spell that is due. trading=False (the watcher's off-hours loop): only hours=always spells,
    and their orders are dropped. Returns the triggers that wake the Fox."""
    from dreadfox import facts, recipes, spell_rules
    spells_ = script_spells()
    if not spells_:
        return []
    now = now or datetime.now(timezone.utc)
    st = _load()
    today = now.astimezone(spell_rules.ET).date().isoformat()
    wake = []
    for sid, r in spells_.items():
        if not trading and r.get("hours") != "always":
            continue
        s = st.setdefault(sid, {})
        if s.get("last_run") and now - datetime.fromisoformat(s["last_run"]) < timedelta(minutes=r["every_min"]):
            continue
        if s.get("day") != today:
            s.update({"day": today, "orders": 0})
        s["last_run"] = now.isoformat(timespec="seconds")
        try:
            code = code_of(sid, r)
            out = run_code(code, r, context(r, sid, positions, quotes, now), _secrets(r.get("secrets") or []))
            if not out["ok"]:
                raise RuntimeError(out["error"])
            res = check_result(out["result"], {**r, "code": code})
        except Exception as e:
            first = not s.get("error")
            s.update({"ok": False, "error": f"{type(e).__name__}: {e}"[:400]})
            log(f"script spell {sid}: {s['error']}")
            game.append("spell_script_failed", spell=sid, error=s["error"])
            if first:                                    # say it once, not every run
                _chat(f"📜 Script spell {r['name']} ({sid}) failed: {s['error']}")
            continue
        s.update({"ok": True, "error": None})
        if res["facts"]:
            facts.publish(sid, res["facts"], res["ttl_min"], prefixes=r.get("publishes") or [], now=now)
        for n in res["notes"]:
            _chat(f"📜 {r['name']} ({sid}): {n}")
        for what, why in res["rejected"]:
            log(f"script spell {sid}: rejected {what}: {why}")
        ph = recipes.phase_of(now)
        for o in res["orders"]:
            if not trading or ph != "regular":
                log(f"script spell {sid}: order {o['then']['do']} {o['symbol']} dropped (outside regular hours)")
                continue
            if s["orders"] >= r["max_orders_per_day"]:
                log(f"script spell {sid}: daily order limit reached")
                break
            sym = o["symbol"]
            if o["then"]["do"] != "buy" and sym not in positions:
                log(f"script spell {sid}: {o['then']['do']} {sym}: not held")
                continue
            rule = {"name": r["name"], "then": o["then"]}
            ctx = spell_rules.Ctx(now=now, quotes=quotes, positions=positions,
                                  price_fn=getattr(broker, "price", None))
            try:
                done = spell_rules._act(broker, rule, sid, sym, ctx, ph)
            except Exception as e:
                log(f"script spell {sid}: {o['then']['do']} {sym} refused: {e}")
                game.append("spell_refused", spell=sid, symbol=sym, action=o["then"]["do"], error=str(e)[:300])
                continue
            if done.startswith("skipped"):
                continue
            s["orders"] += 1
            game.append("spell_fired", spell=sid, name=r["name"], symbol=sym, action=o["then"]["do"], done=done,
                        why=o["why"])
            _chat(f"📜 Script spell {r['name']} ({sid}): {done}" + (f" ({o['why']})" if o["why"] else ""))
        if res["wake"]:
            wake.append({"kind": "spell", "symbol": sid, "detail": f"script spell {r['name']} ({sid}): {res['wake']}"})
    _save(st)
    return wake


def _chat(text: str):
    try:
        from dreadfox import chat
        chat.append("fox", text, note=True)
    except Exception:
        pass


def test(p: dict, broker=None, now=None) -> str:
    """The Fox tries a script he drafted, before the user's Yes: runs it once in the sandbox with the user's
    secrets, publishes nothing and places nothing; shows what it would publish and ask for, and its log."""
    r = validate_script(p)
    now = now or datetime.now(timezone.utc)
    positions, quotes = {}, {}
    if broker is not None:
        try:
            broker.login()
            for s_, q in (broker.positions() or {}).items():
                positions[s_] = {"qty": float(q), "avg_cost": broker.avg_cost(s_) or 0}
                quotes[s_] = {"price": broker.price(s_)}
        except Exception as e:
            positions = {}
            print(f"(holdings unavailable: {e})")
    try:
        sec = _secrets(r["secrets"])
    except ValueError as e:
        return f"NOT RUN: {e}"
    out = run_code(r["code"], r, context(r, "TEST", positions, quotes, now), sec)
    lines = [f"📜 {r['name']}: {describe(r)}"]
    if not out["ok"]:
        lines.append(f"FAILED: {out['error']}")
    else:
        try:
            res = check_result(out["result"], r)
        except ValueError as e:
            lines.append(f"INVALID RESULT: {e}")
        else:
            lines.append(f"would publish {len(res['facts'])} fact(s) for {res['ttl_min']:g} min:")
            for k, v in list(res["facts"].items())[:20]:
                lines.append(f"  {k} = {json.dumps(v, ensure_ascii=False)[:200]}")
            for o in res["orders"]:
                lines.append(f"would ask for: {o['then']} on {o['symbol']} ({o['why']})")
            for what, why in res["rejected"]:
                lines.append(f"rejected: {what}: {why}")
            for n in res["notes"]:
                lines.append(f"note: {n}")
            if res["wake"]:
                lines.append(f"would wake the Fox: {res['wake']}")
    if out.get("log"):
        lines.append("log (last lines):\n" + "\n".join(out["log"].strip().splitlines()[-15:]))
    return "\n".join(lines)
