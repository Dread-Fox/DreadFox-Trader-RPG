"""The mobile web app: a phone-first page for the Fox, served at /m/ through the Cloudflare tunnel.

It reads the same files as the desktop app and calls the same functions (dreadfox.actions, chat, vtrail).
Security:
  - listens on 127.0.0.1 only; the tunnel is the only way in, and Cloudflare Access (one-time email code)
    guards the hostname;
  - every request must carry Cloudflare Access's header (Cf-Access-Jwt-Assertion), so a request that did not
    come through Access is refused (DREADFOX_MOBILE_DEV=1 allows local testing without it);
  - actions (POST) also need the header X-Fox: 1, which another website cannot make a browser send.

  .venv/bin/python -m dreadfox.mobile [--port 6090]       (dreadfox-mobile.service)
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dreadfox import game

HERE = Path(__file__).resolve().parent
STATIC = HERE / "mobile"
DEV = os.environ.get("DREADFOX_MOBILE_DEV") == "1"


# ---------------- data ----------------

def _read(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def state() -> dict:
    from dreadfox import actions
    c = game.cfg()
    out = game.sync()
    sh, lim = out["sheet"], out["limits"]
    acct = sh.get("account") or {"positions": [], "cash": 0}
    hb = game.health_bar(sh, c["start_hp"], color=False)
    wards = _read(game.STATE / "wards.json", {})
    agent = _read(game.STATE / "agent_state.json", {})
    pos = []
    for p in acct.get("positions", []):
        q, px, cost = float(p["qty"]), float(p["price"]), float(p.get("avg_cost") or 0)
        pos.append({"symbol": p["symbol"], "qty": q, "price": px, "value": round(q * px, 2), "cost": cost,
                    "pnl": round((px - cost) * q, 2), "pnl_pct": round((px / cost - 1) * 100, 2) if cost else 0.0,
                    "slot": game.asset_info(p["symbol"], c)["slot"]})
    pos.sort(key=lambda x: -x["value"])
    run = actions.running_session()
    from dreadfox import brain
    return {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "level": sh["level"], "title": sh["title"], "hp": sh["hp"], "peak_hp": sh["peak_hp"],
        "next_level_at": sh["next_level_at"], "health": sh["health"], "xp": sh["xp"],
        "cash": round(float(acct.get("cash", 0)), 2), "buying_power": acct.get("buying_power"),
        "invested": round(sum(x["value"] for x in pos), 2), "gold": hb.get("gold"), "red": hb.get("red"),
        "positions": pos, "brink": wards.get("brink"), "cushion": wards.get("cushion"),
        "agent": {"state": agent.get("state"), "message": agent.get("message"), "ts": agent.get("ts")},
        "running": {"session": run[0], "since": run[1]} if run else None,
        "paused": actions.paused(), "claude_down": bool(brain.claude_status().get("down")),
        "sprites": sprites(agent, sh["health"]),
        "vtrails": vtrails(), "slots": {k: {x: v.get(x) for x in ("cap", "used", "weight", "total_cap", "item_cap",
                                                                    "overweight", "heavy")}
                                         for k, v in lim.get("slots", {}).items() if v.get("used")},
    }


ANIM = HERE / "assets" / "anim"
ANIM_CACHE = game.STATE / "mobile_anim"
FOX_STATES = ("idle", "review", "research", "ponder", "raid", "done")


def anim_bytes(name: str) -> bytes | None:
    """A sprite animation for the phone: the Fox's are recompressed (lossy, ~4x smaller) once and cached;
    the owl's are small already. Only known names (no paths)."""
    src = ANIM / f"{name}.webp"
    if "/" in name or ".." in name or not src.exists():
        return None
    if name.startswith("warden_"):
        return src.read_bytes()
    out = ANIM_CACHE / f"{name}.webp"
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        from PIL import Image, ImageSequence
        im = Image.open(src)
        frames, durs = [], []
        for f in ImageSequence.Iterator(im):
            frames.append(f.convert("RGBA"))
            durs.append(f.info.get("duration", 90))
        ANIM_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        frames[0].save(tmp, "WEBP", save_all=True, append_images=frames[1:], duration=durs, loop=0, quality=72,
                       method=6)
        tmp.replace(out)
    return out.read_bytes()


def sprites(agent: dict, health: str) -> dict:
    """Which animations the Overview shows (the desktop's rules): the Fox by his state (a finished raid or
    'done' rests after 2 minutes), the owl beside him when he just spoke (nod / veto) or is at work."""
    st = agent.get("state") if agent.get("state") in FOX_STATES else "idle"
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(agent["ts"])).total_seconds()
        if st in ("done", "raid") and age > 120:
            st = "idle"
    except (KeyError, ValueError, TypeError):
        pass
    owl = None
    try:
        from dreadfox import chat
        last = next((h for h in reversed(chat.history(20)) if h["role"] == "warden"), None)
        if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last["ts"])).total_seconds() < 90:
            owl = "warden_veto" if last["text"].startswith("VETO") else "warden_nod"
    except Exception:
        pass
    if owl is None:
        studying = _read(game.STATE / "warden" / "status.json", {}).get("state") in ("studying", "hunting")
        if st == "ponder" or studying:
            owl = "warden_idle"
    return {"fox": st, "portrait": f"portrait_{health}", "owl": owl}


def vtrails() -> list:
    """Pending virtual trailing orders with a compact price series for the phone's chart."""
    out = []
    for v in _read(game.STATE / "vtrails.json", []):
        st = v.get("status")
        if not (st in ("active", "handed_over") or (st == "triggered" and not v.get("filled"))):
            continue
        hist = v.get("hist") or []
        t_set = hist[0][0] if hist else 0
        bars = [b for b in (v.get("bars") or []) if not hist or b[0] < t_set][-96:]
        thin = []
        for r in hist[:-1]:                                      # 10-s checks in 5-minute steps, the last live
            if thin and r[0] // 300 == thin[-1][0] // 300:
                thin[-1] = r
            else:
                thin.append(r)
        thin += hist[-1:]
        out.append({k: v.get(k) for k in ("id", "symbol", "side", "qty", "trail_pct", "status", "anchor", "level",
                                          "last_price", "last_check", "waiting", "fired_price", "handed_pct",
                                          "created")}
                   | {"series": [[b[0], b[1]] for b in bars] + [[r[0], r[1]] for r in thin],
                      "set_index": len(bars)})
    return out


def chat_view(n: int = 80) -> dict:
    from dreadfox import chat
    return {"messages": chat.visible(n), "hidden": chat.hidden_count(), "busy": chat.busy()}


def champions() -> list:
    from dreadfox import gadgets, kinds
    c = game.cfg()
    d = gadgets.load()
    ch = gadgets.champions()
    rows = []
    for t, a in sorted(c.get("assets", {}).items()):
        if not a.get("enabled", True) or a.get("unknown"):
            continue
        cur = ch.get(t) or {"gid": "classic"}
        g = cur["gid"]
        asg = d["assign"].get(gadgets.key(g, t)) if g != "classic" else None
        r = d["recipes"].get(g, {}).get("recipe", {}) if asg else {}
        rows.append({"symbol": t, "kind": kinds.name_of(kinds.kind_for(t)), "gid": g,
                     "name": (r.get("title") or r.get("name") or g) if asg else "Fox Classic",
                     "deployed": bool(asg and asg["stage"] == "deployed"),
                     "crowned": (asg or {}).get("crowned", {}).get("at", "")[:10]})
    rows.sort(key=lambda x: (x["gid"] == "classic", x["symbol"]))
    return rows


def inventory() -> list:
    from dreadfox import acquired, gadgets, gadget_exec
    sh = game.sync()["sheet"]
    acct = sh.get("account") or {"positions": []}
    lots = acquired.fox_lots()
    d, ot = gadgets.load(), gadget_exec.open_trades()
    out = []
    for p in acct.get("positions", []):
        s = p["symbol"]
        a = acquired.acquisition(s, p["qty"], lots)
        out.append({"symbol": s, "qty": float(p["qty"]), "value": round(float(p["qty"]) * float(p["price"]), 2),
                    "acquired": a.get("label", ""), "governing": acquired.governing(s, d, ot),
                    "key": acquired.governing_key(s, d, ot)})
    return out


# ---------------- settings (everything on the desktop's Control page) ----------------

def settings_model() -> dict:
    from dreadfox import brain, control_panel as cp, settings as st
    c = cp.load()
    unconf = set(c.get("_unconfirmed", []))

    def field(path, label, kind, opts=None):
        try:
            val = cp.get_path(c, path)
        except (KeyError, TypeError):
            return None
        return {"path": path, "label": label, "kind": kind, "opts": opts, "value": val,
                "not_enforced": cp.not_enforced(path), "unconfirmed": path in unconf, "locked": st.is_locked(path)}
    tabs = {}
    for tab, path, label, kind, opts in cp.FIELDS:
        f = field(path, label, kind, opts)
        if f:
            tabs.setdefault(tab, []).append(f)
    tabs["Skills"] = [f for f in (field(f"skills.{k}.active", f"{sk.get('label', k)}: {sk.get('desc', '')[:80]}", "bool")
                                  for k, sk in c.get("skills", {}).items()) if f]
    seen = {f["path"] for fs in tabs.values() for f in fs}
    tabs["All settings"] = [f for f in (field(pth, pth, cp.kind_of(cp.get_path(c, pth)))
                                        for pth in cp.config_leaves(c)
                                        if pth not in seen and not cp.covered_elsewhere(pth)) if f]
    b = brain.cfg()
    assets = []
    for t, a in sorted(c["assets"].items(), key=lambda x: (x[1]["sectors"][0], x[0])):
        info = game.asset_info(t, c)
        assets.append({"symbol": t, "sector": info["sector"], "element": info["element"],
                       "enabled": a.get("enabled", True), "leveraged": bool(a.get("leveraged")),
                       "trades_24h": {True: "yes", False: "no", None: "?"}[a.get("trades_24h")],
                       "dividend": bool(a.get("dividend")), "item_type": a.get("item_type", "stock"),
                       "added_by": a.get("added_by"), "auto": bool(a.get("auto"))})
    slots = [{"slot": k, "label": m.get("label", k), "role": m.get("role", ""), "caps": m.get("capacity_by_level", [])}
             for k, m in c.get("slots", {}).items() if not k.startswith("_")]
    return {"tabs": [t for t in cp.TABS if t not in ("Controls",)], "fields": tabs,
            "brain": {"roles": {r: b[r] for r in brain.ALL_ROLES}, "role_titles": brain.ALL_ROLES,
                      "backup": b.get("backup", {}), "backup_jobs": brain.BACKUP_JOBS, "local": b["local"],
                      "providers": brain.PROVIDERS, "claude_models": brain.CLAUDE_MODELS, "efforts": brain.EFFORTS,
                      "status": brain.claude_status()},
            "assets": assets, "item_types": list(c.get("item_types", {})),
            "slots": slots, "levels": c.get("levels", []), "unconfirmed": len(unconf)}


def save_settings(body: dict) -> dict:
    from dreadfox import control_panel as cp
    old = cp.load()
    values = {k: (v[0], v[1]) for k, v in (body.get("values") or {}).items()}
    new = cp.apply_settings(old, values, body.get("assets") or {}, body.get("slots") or {})
    cp.save(new, old, reason="phone app")
    return {"ok": True, "saved": len(values) + len(body.get("assets") or {}) + len(body.get("slots") or {})}


# ---------------- actions ----------------

def act(path: str, body: dict) -> dict:
    from dreadfox import actions, chat
    if path == "chat":
        chat.send(str(body.get("text", ""))[:4000])
        return {"ok": True}
    if path == "chat/clear":
        chat.clear_view()
        return {"ok": True}
    if path == "chat/showall":
        chat.show_all()
        return {"ok": True}
    if path == "run-loop":
        return {"ok": True, "message": actions.start_manual_loop(where="the phone")}
    if path == "pause":
        on = actions.set_paused(bool(body.get("on")))
        return {"ok": True, "paused": on}
    if path == "forge":
        return {"ok": actions.forge_now("started from the phone"), "message": "forge started"}
    if path == "hunt":
        return {"ok": True, "message": actions.hunt_now()}
    if path == "settings/save":
        return save_settings(body)
    if path == "universe/add":
        from dreadfox import universe
        syms = [x for x in str(body.get("symbols", "")).replace(",", " ").split() if x]
        res = universe.add(syms, str(body.get("why", "")), by="user")
        return {"ok": bool(res["added"] or res["already"]), **res}
    if path == "run-session":
        import subprocess
        sess = str(body.get("session", ""))
        if sess not in ("premarket", "open", "preclose", "close", "event"):
            raise ValueError("unknown session")
        if actions.running_session():
            raise ValueError("the Fox is already running")
        subprocess.Popen(["systemd-run", "--user", "--collect", f"--unit=dreadfox-{sess}-phone-{int(time.time())}",
                          f"--working-directory={HERE.parent}", "--property=TimeoutStartSec=45min",
                          str(HERE / "run_fox.sh"), sess], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "message": f"'{sess}' run started"}
    if path == "brain/test":
        from dreadfox import brain
        ok, out = brain.test(str(body.get("role", "chat")))
        return {"ok": ok, "message": out}
    if path == "vtrail/cancel":
        from rh_individual import vtrail
        v = vtrail.cancel(str(body["id"]), "cancelled by the user on the phone")
        chat.append("system", f"🛡 You cancelled the virtual trailing {v['side']} {v['qty']} {v['symbol']} "
                              f"({v['id']}) from the phone.", note=True)
        return {"ok": True}
    raise KeyError(path)


# ---------------- HTTP ----------------

class Handler(BaseHTTPRequestHandler):
    server_version = "DreadFox"

    def log_message(self, *a):
        pass

    def _allowed(self) -> bool:
        return DEV or bool(self.headers.get("Cf-Access-Jwt-Assertion"))

    def _send(self, code: int, body, ctype="application/json; charset=utf-8", cache: str = "no-store"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(data)))
        self.send_header("cache-control", cache)
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("referrer-policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._allowed():
            return self._send(403, {"error": "only through Cloudflare Access"})
        path = self.path.split("?")[0]
        q = dict(x.split("=", 1) for x in self.path.split("?", 1)[1].split("&") if "=" in x) if "?" in self.path else {}
        try:
            if path in ("/m", "/m/", "/m/index.html"):
                if path == "/m":
                    self.send_response(301)
                    self.send_header("location", "/m/")
                    self.end_headers()
                    return
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path.startswith("/m/anim/") and path.endswith(".webp"):
                data = anim_bytes(path[len("/m/anim/"):-len(".webp")])
                if data is None:
                    return self._send(404, {"error": "no such animation"})
                return self._send(200, data, "image/webp", cache="private, max-age=604800")
            if path == "/m/api/state":
                return self._send(200, state())
            if path == "/m/api/chat":
                return self._send(200, chat_view())
            if path == "/m/api/champions":
                return self._send(200, champions())
            if path == "/m/api/inventory":
                return self._send(200, inventory())
            if path == "/m/api/settings":
                return self._send(200, settings_model())
            if path == "/m/api/models":
                from urllib.parse import unquote
                from dreadfox import brain
                prov = unquote(q.get("provider", "claude"))
                try:
                    return self._send(200, {"models": brain.list_models(prov)})
                except Exception:
                    return self._send(200, {"models": [], "error": brain.not_reachable_hint(prov, brain.local_url(prov))})
            if path == "/m/api/explain":
                from urllib.parse import unquote
                from dreadfox import acquired
                return self._send(200, {"text": acquired.explain(unquote(q.get("key", "classic")),
                                                                 unquote(q.get("sym", "")) or None)})
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        if not self._allowed():
            return self._send(403, {"error": "only through Cloudflare Access"})
        if self.headers.get("X-Fox") != "1":
            return self._send(403, {"error": "missing X-Fox header"})
        path = self.path.split("?")[0]
        if not path.startswith("/m/api/"):
            return self._send(404, {"error": "not found"})
        try:
            n = min(int(self.headers.get("content-length") or 0), 20000)
            body = json.loads(self.rfile.read(n) or b"{}")
            return self._send(200, act(path[len("/m/api/"):], body))
        except KeyError as e:
            return self._send(404, {"error": f"unknown action {e}"})
        except Exception as e:
            return self._send(400, {"error": f"{e}"})


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=6090)
    a = ap.parse_args(argv)
    def warm():                                          # make the phone copies of the sprites ahead of time
        for f in sorted(ANIM.glob("*.webp")):
            try:
                anim_bytes(f.stem)
            except Exception:
                pass
    import threading
    threading.Thread(target=warm, daemon=True, name="sprites").start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    print(f"mobile app on http://127.0.0.1:{a.port}/m/", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
