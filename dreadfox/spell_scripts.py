"""Script spells: tools the Fox writes in Python from the user's description, using any outside API (the user's rule,
2026-12-10: "always allow the fox to use external tools outside of the current project's API library to build
spells: script tools that can run and affect the account's overall trading or provide sharable information to other
tools and logical loops").

What keeps them safe enough to run on a real-money account:
  * the user's Yes covers the EXACT code: the card in the chat shows it in full, with the hosts it may reach, the
    secrets it gets and whether it may trade; the saved file is pinned by its SHA-256 and a changed file
    never runs (an edit is a new card);
  * it runs in a bubblewrap sandbox: the home directory (Robinhood session, local.json, the app's state and
    config) does not exist in there, the environment is empty but for the secrets it declared, it reaches only its
    declared hosts (enforced in the sandbox's Python), with CPU, memory, file and time limits; no bwrap = it doesn't run;
  * it trades and reads the account AS APPROVED: inside the sandbox `import spell` gives it the live account
    (spell.account(), positions(), price(), quote(), bars(), open_orders(), facts) and, if the user approved
    trading (may_order), spell.buy / sell / trail / stop / limit_sell / cancel, placed at once by the app (the
    Robinhood login never enters the sandbox) through rh_individual.broker: every guard (kill switch, allowlist,
    wards, slots, sell scope, enchanted items' shares, custom guards) and the Oath of the Iron Purse, within its
    approved order_hours (regular, or extended too) and max_orders_per_day;
  * what it publishes are FACTS (dreadfox/facts.py) under the key prefixes the user approved: data for rule spells
    ("fact" conditions), Tide Harvest (dividend:<SYM>), the Fox's loops and chat. Never instructions.

The spell:
  {"name": "...", "kind": "script", "code": "<python>", "every_min": 60, "hours": "market"|"always",
   "domains": ["api.example.com"], "secrets": ["EXAMPLE_KEY"], "publishes": ["dividend:"], "may_order": false,
   "order_hours": "regular"|"extended", "max_orders_per_day": 3, "timeout_s": 60, "why": "..."}
The code defines run(ctx) -> dict. ctx: {"now", "phase", "spell", "holdings": {SYM: {qty, avg_cost, price}},
"account": {equity, cash, invested}, "universe": {SYM: {sector, item_type}}, "facts": {key: value},
"secrets": {NAME: value}}. It returns any of:
  {"facts": {key: value}, "ttl_min": 1440, "notes": ["told to the user in chat"], "wake": "why the Fox should look",
   "orders": [{"do": "sell"|"trail"|"stop"|"buy", "symbol": "SYM", ...the action spell's settings (pct, trail_pct,
              below_pct, dollars, pct_of_equity)..., "why": "..."}]}
Live calls (import spell): data calls return the value or raise spell.SpellError; trade calls return
{"ok": true, "done": "sold 5 NVDA"} or {"ok": false, "error": "why it was refused"}:
  spell.buy(SYM, qty= | dollars= | pct_of_equity=)   spell.sell(SYM, qty= | pct=)   spell.trail(SYM, trail_pct=
  "auto"|N, pct=100)   spell.stop(SYM, below_pct=N)   spell.limit_sell(SYM, qty, price)   spell.cancel(order_id)
  spell.can_trade() -> {ok, reason, phase, orders_left}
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
MARK = "\x1e@@SPELL@@"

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
MARK = "\x1e@@SPELL@@"
_in = sys.stdin
ctx = json.loads(_in.readline())
real = sys.stdout
sys.stdout = sys.stderr
import types
spell = types.ModuleType("spell")
class SpellError(Exception):
    pass
def _call(op, **args):
    real.write(MARK + "REQ" + json.dumps({"op": op, "args": args}, default=str) + "\n")
    real.flush()
    line = _in.readline()
    if not line:
        raise SpellError("the app stopped answering")
    return json.loads(line)
def _data(op, **args):
    r = _call(op, **args)
    if not r.get("ok"):
        raise SpellError(r.get("error", "failed"))
    return r.get("value")
spell.SpellError = SpellError
spell.account = lambda: _data("account")
spell.positions = lambda: _data("positions")
spell.price = lambda symbol: _data("price", symbol=symbol)
spell.quote = lambda symbol: _data("quote", symbol=symbol)
spell.bars = lambda symbol, interval="day", span="3month": _data("bars", symbol=symbol, interval=interval, span=span)
spell.open_orders = lambda: _data("open_orders")
spell.fact = lambda key: _data("fact", key=key)
spell.facts = lambda prefix="": _data("facts", prefix=prefix)
spell.can_trade = lambda: _data("can_trade")
spell.buy = lambda symbol, qty=None, dollars=None, pct_of_equity=None, why="": _call(
    "buy", symbol=symbol, qty=qty, dollars=dollars, pct_of_equity=pct_of_equity, why=why)
spell.sell = lambda symbol, qty=None, pct=None, why="": _call("sell", symbol=symbol, qty=qty, pct=pct, why=why)
spell.trail = lambda symbol, trail_pct="auto", pct=100, why="": _call("trail", symbol=symbol, trail_pct=trail_pct,
                                                                     pct=pct, why=why)
spell.stop = lambda symbol, below_pct, why="": _call("stop", symbol=symbol, below_pct=below_pct, why=why)
spell.limit_sell = lambda symbol, qty, price, why="": _call("limit_sell", symbol=symbol, qty=qty, price=price, why=why)
spell.cancel = lambda order_id, why="": _call("cancel", order_id=order_id, why=why)
sys.modules["spell"] = spell
ns = {"__name__": "spell_main"}
code = open("/spell/main.py").read()
exec(compile(code, "spell.py", "exec"), ns)
out = ns["run"](ctx)
real.write(MARK + "RESULT" + json.dumps(out if out is not None else {}, default=str) + "\n")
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
    order_hours = p.get("order_hours", "regular")
    if order_hours not in ("regular", "extended"):
        raise ValueError("order_hours: regular (9:30-16:00 ET) or extended (also pre-market and after-hours)")
    out = {"name": name, "kind": "script", "enabled": bool(p.get("enabled", True)), "code": code,
           "every_min": _num(p.get("every_min", 60), "every_min", 1, 10080, int), "hours": hours,
           "domains": domains, "secrets": secrets, "publishes": pubs, "may_order": may, "order_hours": order_hours,
           "max_orders_per_day": _num(p.get("max_orders_per_day", 3), "max_orders_per_day", 1, 50, int),
           "timeout_s": _num(p.get("timeout_s", 60), "timeout_s", 5, 300, int),
           "why": str(p.get("why", "")).strip()[:600], "icon": str(p.get("icon") or "📜")[:4],
           "tickers": [], "sectors": []}
    return out


def describe(r: dict) -> str:
    lines = (r.get("code") or "").count("\n") + 1 if r.get("code") else r.get("lines", "?")
    what = []
    if r.get("publishes"):
        what.append("publishes facts under " + ", ".join(r["publishes"]))
    what.append("reads your account live (holdings, cash, prices, bars, open orders)")
    what.append(f"TRADES: up to {r['max_orders_per_day']} orders a day (buy, sell, trailing stops, stops, limit "
                f"sells, cancels), {'regular and extended hours' if r.get('order_hours') == 'extended' else 'regular hours'}"
                ", each through every guard and the Oath" if r.get("may_order") else "never trades")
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


def run_code(code: str, r: dict, ctx: dict, secrets: dict, handler=None) -> dict:
    """Run the code once in the sandbox: {"ok", "result"?, "error"?, "log"} (log = its stderr, last 4000 chars).
    handler(op, args) -> reply answers the script's live calls (the `spell` module: account data, trades);
    without one every call is refused."""
    import selectors
    import threading
    import time
    timeout = int(r.get("timeout_s", 60))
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
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             bufsize=1, preexec_fn=_limits(timeout))
        err = []
        th = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
        th.start()
        result, error, calls = None, None, 0
        deadline = time.monotonic() + timeout
        try:
            p.stdin.write(json.dumps({**ctx, "secrets": secrets}, default=str) + "\n")
            p.stdin.flush()
            sel = selectors.DefaultSelector()
            sel.register(p.stdout, selectors.EVENT_READ)
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    error = f"timed out after {timeout} s"
                    break
                if not sel.select(timeout=left):
                    continue
                line = p.stdout.readline()
                if not line:
                    break
                if not line.startswith(MARK):
                    continue                             # stray output on the real stdout
                body = line[len(MARK):]
                if body.startswith("RESULT"):
                    try:
                        result = json.loads(body[6:])
                    except ValueError as e:
                        error = f"result is not JSON: {e}"
                    break
                if body.startswith("REQ"):
                    calls += 1
                    try:
                        req = json.loads(body[3:])
                        reply = ({"ok": False, "error": "too many calls in one run (500)"} if calls > 500 else
                                 handler(str(req.get("op")), req.get("args") or {}) if handler else
                                 {"ok": False, "error": "no live access in this run"})
                    except Exception as e:
                        reply = {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}
                    p.stdin.write(json.dumps(reply, default=str) + "\n")
                    p.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            error = error or f"the sandbox stopped: {e}"
        finally:
            if p.poll() is None:
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            th.join(timeout=2)
        log = "".join(err)
        for v in secrets.values():                       # never echo a secret into logs or chat
            if v and len(v) >= 4:
                log = log.replace(v, "***")
        log = log[-4000:]
        if error is None and result is None:
            last = [x for x in log.strip().splitlines() if x.strip()][-1:] or [f"exit {p.returncode}"]
            error = last[0][:300]
        if error is None and not isinstance(result, dict):
            error = "run(ctx) must return a dict"
        if error:
            return {"ok": False, "error": error, "log": log}
        return {"ok": True, "result": result, "log": log}


SYM = re.compile(r"^[A-Z][A-Z.\-]{0,9}$")
INTERVALS = ("5minute", "10minute", "hour", "day", "week")
SPANS = ("day", "week", "month", "3month", "year", "5year")
TRADES = ("buy", "sell", "trail", "stop", "limit_sell", "cancel")


class Gate:
    """Answers a script's live calls. Account data always; trades only as the approved spell allows them
    (may_order, order_hours, max_orders_per_day), every order through rh_individual.broker's guards and the Oath.
    live=False (the Fox's test before the Yes): real data, trades only described, never placed."""

    def __init__(self, broker, r: dict, sid: str, day_row: dict, now=None, live: bool = True, log=print):
        self.b, self.r, self.sid, self.row, self.live, self.log = broker, r, sid, day_row, live, log
        self.now = now
        self.done = []                                  # [(op, args, reply)]
        self._acct = None

    # ---- data ----
    def _account(self) -> dict:
        if self._acct is None:
            if self.b is not None and hasattr(self.b, "live_account"):
                a = self.b.live_account()
            else:                                       # the app's latest snapshot
                a = json.loads((game.STATE / "account.json").read_text())
                a = {"cash": a.get("cash"), "total_value": a.get("equity") or a.get("total_value"),
                     "positions": a.get("positions", [])}
            self._acct = a
        return self._acct

    def _positions(self) -> dict:
        return {x["symbol"]: {"qty": float(x["qty"]), "avg_cost": float(x.get("avg_cost") or 0),
                              "price": float(x.get("price") or 0)} for x in self._account().get("positions", [])}

    def _sym(self, a) -> str:
        sym = str(a.get("symbol", "")).upper().strip()
        if not SYM.match(sym):
            raise ValueError(f"not a ticker: {sym!r}")
        return sym

    def _phase(self) -> str:
        from dreadfox import recipes
        return recipes.phase_of(self.now or datetime.now(timezone.utc))

    def trade_block(self) -> str | None:
        """Why the approved design does not allow a trade right now (None = allowed)."""
        if not self.r.get("may_order"):
            return "this spell was approved without trading (may_order false)"
        ph = self._phase()
        if ph != "regular" and not (ph == "extended" and self.r.get("order_hours") == "extended"):
            return f"outside this spell's approved trading hours ({self.r.get('order_hours', 'regular')}; now {ph})"
        if self.row.get("orders", 0) >= self.r["max_orders_per_day"]:
            return f"this spell's daily limit of {self.r['max_orders_per_day']} orders is used up"
        return None

    def __call__(self, op: str, a: dict) -> dict:
        try:
            v = self._trade(op, a) if op in TRADES else self._data(op, a)
            reply = {"ok": True, "value" if op not in TRADES else "done": v}
        except Exception as e:
            reply = {"ok": False, "error": f"{type(e).__name__}: {e}"[:400] if not isinstance(e, ValueError)
                     else str(e)[:400]}
        if op in TRADES:
            self.done.append((op, a, reply))
        return reply

    def _data(self, op: str, a: dict):
        from dreadfox import facts
        if op == "account":
            x = self._account()
            return {k: x.get(k) for k in ("cash", "buying_power", "total_value", "pending_deposits")}
        if op == "positions":
            return self._positions()
        if op == "price":
            sym = self._sym(a)
            if self.b is not None and hasattr(self.b, "price"):
                return float(self.b.price(sym))
            return self._positions().get(sym, {}).get("price")
        if op == "quote":
            return self.b.quote(self._sym(a))
        if op == "bars":
            iv, sp = a.get("interval", "day"), a.get("span", "3month")
            if iv not in INTERVALS or sp not in SPANS:
                raise ValueError(f"bars: interval {'|'.join(INTERVALS)}, span {'|'.join(SPANS)}")
            return self.b.historicals(self._sym(a), iv, sp)
        if op == "open_orders":
            return self.b.open_orders_brief()
        if op == "fact":
            return facts.get(str(a.get("key", "")))
        if op == "facts":
            return {k: v["value"] for k, v in facts.all_(str(a.get("prefix", ""))).items()}
        if op == "can_trade":
            why = self.trade_block()
            return {"ok": why is None, "reason": why, "phase": self._phase(),
                    "orders_left": max(0, self.r["max_orders_per_day"] - self.row.get("orders", 0)),
                    "live": self.live}
        raise ValueError(f"unknown call {op!r}")

    def _trade(self, op: str, a: dict) -> str:
        from dreadfox import spell_rules
        why_block = self.trade_block()
        if why_block:
            raise ValueError(why_block)
        ph = self._phase()
        ext = ph != "regular"
        why = f"script spell {self.r['name']} ({self.sid})" + (f": {str(a['why'])[:120]}" if a.get("why") else "")
        if op == "cancel":
            oid = str(a.get("order_id", ""))
            if not re.match(r"^[0-9a-fA-F\-]{8,64}$", oid):
                raise ValueError("cancel: order_id")
            desc = f"cancelled order {oid}"
            action = lambda: self.b.cancel(oid, why)                                  # noqa: E731
            sym = ""
        else:
            sym = self._sym(a)
            qty = a.get("qty")
            if qty is not None:
                qty = int(float(qty))
                if qty < 1:
                    raise ValueError("qty: a whole number of shares, at least 1")
            if op == "limit_sell":
                px = float(a.get("price") or 0)
                if qty is None or px <= 0:
                    raise ValueError("limit_sell: qty and price")
                desc = f"limit sell {qty} {sym} at {px:.2f}"
                action = lambda: self.b.limit_sell(sym, qty, px, why, extended=ext,  # noqa: E731
                                                   tif="gfd" if ext else "gtc")
            elif op in ("buy", "sell") and qty is not None:
                desc = f"{'bought' if op == 'buy' else 'sold'} {qty} {sym}"
                if ext:
                    action = lambda: self.b.session_order(op, sym, qty, why)             # noqa: E731
                elif op == "buy":
                    action = lambda: self.b.buy_market(sym, qty, why)                    # noqa: E731
                else:
                    action = lambda: self.b.exit_market(sym, qty, why)                   # noqa: E731
            else:
                then = {"do": op}
                for k in ("dollars", "pct_of_equity", "pct", "trail_pct", "below_pct"):
                    if a.get(k) is not None:
                        then[k] = a[k]
                if op == "sell" and "pct" not in then:
                    raise ValueError("sell: qty or pct")
                if op == "buy" and not ({"dollars", "pct_of_equity"} & set(then)):
                    raise ValueError("buy: qty, dollars or pct_of_equity")
                if op == "stop" and ext:
                    raise ValueError("stops are placed in regular hours only")
                then = spell_rules.validate({"name": self.r["name"], "kind": "action",
                                             "targets": "watchlist" if op == "buy" else "holdings",
                                             "when": [{"block": "time", "days": list(spell_rules.DAYS)}],
                                             "then": then})["then"]
                desc = f"{op} {sym} {json.dumps({k: v for k, v in then.items() if k != 'do'})}"
                rule = {"name": self.r["name"], "then": then}

                def action():
                    ctx = spell_rules.Ctx(now=self.now or datetime.now(timezone.utc), positions=self._positions(),
                                          price_fn=getattr(self.b, "price", None))
                    return spell_rules._act(self.b, rule, self.sid, sym, ctx, ph)
        if not self.live:
            self.row["orders"] = self.row.get("orders", 0) + 1
            return f"TEST: would {desc} (not placed)"
        res = action()
        done = res if isinstance(res, str) else desc
        if done.startswith("skipped"):
            return done
        self.row["orders"] = self.row.get("orders", 0) + 1
        self._acct = None                               # the account changed
        game.append("spell_fired", spell=self.sid, name=self.r["name"], symbol=sym, action=op, done=done,
                    why=str(a.get("why", ""))[:200])
        _chat(f"📜 Script spell {self.r['name']} ({self.sid}): {done}"
              + (f" ({str(a['why'])[:200]})" if a.get("why") else ""))
        self.log(f"script spell {self.sid}: {done}")
        return done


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
            out["rejected"].append(("order", "this spell was approved without trading (may_order false)"))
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
    """Run every script spell that is due. trading=False (the watcher's off-hours loop): only hours=always spells
    run. Each one reads the account live and trades as its approved design allows (Gate). Returns the triggers
    that wake the Fox."""
    from dreadfox import facts, spell_rules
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
        gate = Gate(broker, r, sid, s, now=now, live=True, log=log)
        try:
            code = code_of(sid, r)
            out = run_code(code, r, context(r, sid, positions, quotes, now), _secrets(r.get("secrets") or []),
                           handler=gate)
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
            _save(st)                                    # trades it made before failing are counted
            continue
        s.update({"ok": True, "error": None})
        if res["facts"]:
            facts.publish(sid, res["facts"], res["ttl_min"], prefixes=r.get("publishes") or [], now=now)
        for n in res["notes"]:
            _chat(f"📜 {r['name']} ({sid}): {n}")
        for what, why in res["rejected"]:
            log(f"script spell {sid}: rejected {what}: {why}")
        for o in res["orders"]:                          # orders it returned instead of placing them itself
            rep = gate(o["then"]["do"], {"symbol": o["symbol"], "why": o["why"],
                                         **{k: v for k, v in o["then"].items() if k != "do"}})
            if not rep["ok"]:
                log(f"script spell {sid}: {o['then']['do']} {o['symbol']} refused: {rep['error']}")
        for op, a, rep in gate.done:
            if not rep["ok"]:
                game.append("spell_refused", spell=sid, symbol=a.get("symbol"), action=op, error=rep["error"][:300])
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
    secrets and the live account data; publishes nothing and places nothing (trades are described, not sent)."""
    r = validate_script(p)
    now = now or datetime.now(timezone.utc)
    positions, quotes = {}, {}
    if broker is not None:
        try:
            broker.login()
            for x in broker.live_account()["positions"]:
                positions[x["symbol"]] = {"qty": x["qty"], "avg_cost": x["avg_cost"]}
                quotes[x["symbol"]] = {"price": x["price"]}
        except Exception as e:
            print(f"(holdings unavailable: {e})")
    try:
        sec = _secrets(r["secrets"])
    except ValueError as e:
        return f"NOT RUN: {e}"
    gate = Gate(broker, r, "TEST", {"orders": 0}, now=now, live=False)
    out = run_code(r["code"], r, context(r, "TEST", positions, quotes, now), sec, handler=gate)
    lines = [f"📜 {r['name']}: {describe(r)}"]
    for op, a, rep in gate.done:
        lines.append(f"trade call {op}({', '.join(f'{k}={v}' for k, v in a.items() if v not in (None, ''))}): "
                     + (rep.get("done") if rep["ok"] else f"REFUSED: {rep['error']}"))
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
                rep = gate(o["then"]["do"], {"symbol": o["symbol"], "why": o["why"],
                                             **{k: v for k, v in o["then"].items() if k != "do"}})
                lines.append(f"returned order {o['then']['do']} {o['symbol']}: "
                             + (rep.get("done") if rep["ok"] else f"REFUSED: {rep['error']}"))
            for what, why in res["rejected"]:
                lines.append(f"rejected: {what}: {why}")
            for n in res["notes"]:
                lines.append(f"note: {n}")
            if res["wake"]:
                lines.append(f"would wake the Fox: {res['wake']}")
    if out.get("log"):
        lines.append("log (last lines):\n" + "\n".join(out["log"].strip().splitlines()[-15:]))
    return "\n".join(lines)
