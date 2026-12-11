"""The browser version of the Dread Fox app (like for like with the desktop app), served through the Cloudflare
tunnel at the root of the hostname. Same pages, same data, same functions as the desktop app.

Security (the user's choice, 2026-11-30): it listens on 127.0.0.1 only, so the tunnel is the only way in, and the
tunnel's Cloudflare Access rules (email code and/or an IP allow/bypass rule) decide who reaches it. Actions (POST)
need the header X-Fox: 1, which another website cannot make a browser send.

  .venv/bin/python -m dreadfox.web [--port 6090]       (dreadfox-web.service)
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dreadfox import game, skin

HERE = Path(__file__).resolve().parent
STATIC = HERE / "web"


def build() -> str:
    """The web app's version: changes whenever its files change. The asset links carry it (no stale copy from any
    cache) and an open page reloads itself when it differs from the version it started with."""
    return str(max(int(f.stat().st_mtime) for f in STATIC.iterdir() if f.is_file()))


def skin_model() -> dict:
    """What the page needs to speak the chosen skin: its id, whether the user chose yet, its words, every skin."""
    cur = skin.current()
    return {"id": cur, "chosen": skin.chosen(), "words": skin.words(cur),
            "skins": [{**skin.info(n), "accent": skin.color("#d9a441", n)} for n in skin.available()]}


def index_html() -> bytes:
    v = build()
    html = (STATIC / "index.html").read_text()
    for a in ("app.css", "app.js"):
        html = html.replace(f"/static/{a}\"", f"/static/{a}?v={v}&s={skin.current()}\"")
    model = json.dumps(skin_model(), ensure_ascii=False).replace("</", "<\\/")
    return html.replace("<head>", f'<head><meta name="fox-build" content="{v}"><script>window.SKIN = {model};</script>', 1).encode()


def skin_static(name: str, data: bytes) -> bytes:
    """app.js / app.css in the chosen skin's colours (the DreadFox palette repainted)."""
    pal = skin.palette()
    if not pal or name not in ("app.js", "app.css"):
        return data
    import re
    txt = data.decode()
    return re.sub("|".join(re.escape(k) for k in pal), lambda m: pal[m.group(0).lower()], txt, flags=re.I).encode()
JOBS = {}                                                # background jobs (rescans, breeding): id -> status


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
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "build": build(),
        "level": sh["level"], "title": sh["title"], "hp": sh["hp"], "peak_hp": sh["peak_hp"],
        "next_level_at": sh["next_level_at"], "health": sh["health"], "xp": sh["xp"],
        "cash": round(float(acct.get("cash", 0)), 2), "buying_power": game.mana_of(acct)[0],
        "mana_ts": game.mana_of(acct)[1], "mana_estimate": game.mana_of(acct)[2],
        "pending_deposits": acct.get("pending_deposits") or 0,
        "invested": round(sum(x["value"] for x in pos), 2), "gold": hb.get("gain_pnl"), "red": hb.get("loss_pnl"),
        "bars": {k: hb.get(k) for k in ("segments", "seg_cash", "seg_gold", "seg_red", "seg_damage", "mana_segments",
                                        "equity", "peak_hp", "cash", "gain_value", "gain_pnl", "loss_value", "loss_pnl",
                                        "mana", "peak_mana", "borrowed")},   # the desktop app's HP and mana bars
        "positions": pos, "brink": wards.get("brink"), "cushion": wards.get("cushion"),
        "agent": {"state": agent.get("state"), "message": agent.get("message"), "ts": agent.get("ts")},
        "running": {"session": run[0], "since": run[1]} if run else None,
        "paused": actions.paused(), "claude_down": bool(brain.claude_status().get("down")),
        "sprites": sprites(agent, sh["health"]),
        "vtrails": vtrails(), "slots": {k: {x: v.get(x) for x in ("cap", "used", "weight", "total_cap", "item_cap",
                                                                    "overweight", "heavy")}
                                         for k, v in lim.get("slots", {}).items() if v.get("used")},
    }


ANIM = HERE / "assets" / "anim"                         # DreadFox's art; a skin's own comes from skin.anim()
ANIM_CACHE = game.STATE / "web_anim"                    # browser copies, one folder per skin
FOX_STATES = ("idle", "review", "research", "ponder", "raid", "done")


def anim_bytes(name: str, sk: str | None = None) -> bytes | None:
    """A sprite animation for the browser: the Fox's are recompressed (lossy, ~4x smaller) once and cached;
    the owl's are small already. Only known names (no paths)."""
    if "/" in name or ".." in name:
        return None
    sk = sk if sk in skin.available() else skin.current()
    src = skin.anim(name, sk)
    if not src.exists():
        return None
    once = name in PLAY_ONCE                            # the desktop plays these once (finales, the owl's nod/veto)
    if name.startswith("warden_") and not once:
        return src.read_bytes()
    out = ANIM_CACHE / sk / f"{name}.webp"
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        from PIL import Image, ImageSequence
        im = Image.open(src)
        frames, durs = [], []
        for f in ImageSequence.Iterator(im):
            frames.append(f.convert("RGBA"))
            durs.append(f.info.get("duration", 90))
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        frames[0].save(tmp, "WEBP", save_all=True, append_images=frames[1:], duration=durs, loop=1 if once else 0,
                       quality=72 if not name.startswith("warden_") else 90, method=6)
        tmp.replace(out)
    return out.read_bytes()


PLAY_ONCE = {"done", "raid", "warden_nod", "warden_veto"}
_MS = {}


def anim_ms(name: str) -> int:
    """How long one pass of an animation lasts (ms), so the page can rest the Fox after a finale like the desktop."""
    if name not in _MS:
        try:
            from PIL import Image, ImageSequence
            _MS[name] = sum(max(40, f.info.get("duration", 100)) for f in ImageSequence.Iterator(Image.open(skin.anim(name))))
        except Exception:
            _MS[name] = 0
    return _MS[name]


def still_png(name: str, h: int, sk: str | None = None) -> bytes | None:
    """The first frame of an animation as a PNG (the Inventory's portrait, as on the desktop)."""
    if "/" in name or ".." in name:
        return None
    src = skin.anim(name, sk if sk in skin.available() else None)
    if not src.exists():
        return None
    import io
    from PIL import Image
    im = Image.open(src).convert("RGBA")
    h = max(40, min(600, h))
    im = im.resize((round(im.width * h / im.height), h), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


BATTLE_ART = HERE / "assets" / "battle"


def battle_png(name: str) -> bytes | None:
    """The Battlefield's unit and banner art; '<unit>_ghost' = the desktop's pale phantom squad."""
    ghost = name.endswith("_ghost")
    base = name[:-len("_ghost")] if ghost else name
    src = BATTLE_ART / f"{base}.png"
    if "/" in name or ".." in name or not src.exists():
        return None
    if not ghost:
        return src.read_bytes()
    import io
    from PIL import Image
    im = Image.open(src).convert("RGBA")
    r, g, b_, a = im.split()
    im = Image.blend(im, Image.new("RGBA", im.size, (159, 176, 255, 0)), 0.45)
    im.putalpha(a.point(lambda v: v * 0.25))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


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
    return {"fox": st, "portrait": f"portrait_{health}", "owl": owl, "fox_ms": anim_ms(st) if st in PLAY_ONCE else 0,
            "fox_since": agent.get("ts")}


def vtrails() -> list:
    """Pending virtual trailing orders with a compact price series for the browser's chart."""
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


def warden_chat_view(n: int = 80) -> dict:
    from dreadfox import brain, warden_chat as wc
    return {"messages": wc.visible(n), "hidden": wc.hidden_count(), "busy": wc.busy(),
            "brain": brain.describe("warden", job="warden")}


def chat_view(n: int = 80) -> dict:
    from dreadfox import chat
    from dreadfox import approvals, confirmations, settings as st
    return {"messages": chat.visible(n), "hidden": chat.hidden_count(), "busy": chat.busy(),
            "confirm": confirmations.pending(), "proposals": st._read(st.PENDING, []), "loss": approvals.pending()}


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
    from dreadfox import skills as skills_mod, spells as spells_mod
    spell_rows = spells_mod.listing(c)
    seen = {f["path"] for fs in tabs.values() for f in fs} | {r["path"] for r in spell_rows}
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
                      "status": brain.claude_status(), "claude_account": b.get("claude_account", {})},
            "assets": assets, "sector_groups": cp.sector_groups(c), "exdiv": _exdiv(c), "item_types": list(c.get("item_types", {})),
            "slots": slots, "levels": c.get("levels", []), "unconfirmed": len(unconf),
            "sessions": sessions_model(c), "pack_url": __import__("dreadfox.pack", fromlist=["RELEASE_URL"]).RELEASE_URL,
            "spells": spell_rows, "spell_kinds": spells_mod.KINDS,
            "skills": skills_mod.ranked(), "skill_layers": dict(skills_mod.LAYERS),
            "spell_suggestions": spells_mod.suggestions()}


def _exdiv(c: dict) -> dict:
    """Each ticker's next ex-dividend date from the cache (a stale cache is refreshed in the background)."""
    from dreadfox import dividends
    try:
        dividends.refresh_in_background(c)
        return dividends.upcoming(c)
    except Exception:
        return {}


def sessions_model(c: dict) -> dict:
    """The Sessions page: every session (scheduled first, in config order) and the choices it offers."""
    from dreadfox import sessions as sess
    rows = []
    for name, m in sess.normalize(c.get("sessions", {})).items():
        if name.startswith("_"):
            continue
        k = sess.kind(name)
        rows.append({"name": name, "kind": k, "builtin": name in sess.BUILTIN or k == "triggered", **m,
                     "describe": sess.describe(m) if k == "scheduled" else ""})
    return {"rows": rows, "days": sess.DAYS, "when": sess.WHEN, "reserved": sorted(sess.RESERVED),
            "runnable": sess.runnable(c.get("sessions", {}))}


def save_settings(body: dict) -> dict:
    from dreadfox import control_panel as cp
    old = cp.load()
    values = {k: (v[0], v[1]) for k, v in (body.get("values") or {}).items()}
    ss = body.get("sessions")
    new = cp.apply_settings(old, values, body.get("assets") or {}, body.get("slots") or {},
                            sessions=ss if isinstance(ss, dict) and ss else None)
    cp.save(new, old, reason="browser app")
    return {"ok": True, "saved": len(values) + len(body.get("assets") or {}) + len(body.get("slots") or {})
            + (1 if ss else 0), "replanned": new.get("sessions") != old.get("sessions")}


# ---------------- actions ----------------

def act(path: str, body: dict) -> dict:
    from dreadfox import actions, chat
    if path == "chat":
        chat.send(str(body.get("text", "")))
        return {"ok": True}
    if path == "chat/clear":
        chat.clear_view()
        return {"ok": True}
    if path == "chat/proposal":                       # Apply / Reject a setting change the Fox proposed
        from dreadfox import settings as st
        pid = str(body.get("id", ""))
        if body.get("apply"):
            it = st.apply(pid)
            chat.append("system", f"Applied: {it['path']} {it['old']} → {it['new']}")
        else:
            st.reject(pid)
            chat.append("system", f"Rejected change {pid}")
        return {"ok": True}
    if path == "chat/loss":                           # the user's answer to "sell at a loss?" (no answer = hold)
        from dreadfox import approvals
        rid = str(body.get("id", ""))
        item = next((r for r in approvals.pending() if r["id"] == rid), None)
        if not item:
            raise ValueError("that request is gone (answered or expired)")
        if not body.get("sell"):
            approvals.resolve(rid)
            chat.append("system", "You chose to hold (the Oath stands).")
            return {"ok": True}
        try:
            approvals.sell_at_loss(rid)
            chat.append("system", f"Sold {item['qty']} {item['symbol']} at a loss (your approval).")
        except Exception as e:
            chat.append("system", f"Could not sell {item['symbol']}: {e}")
            raise
        return {"ok": True}
    if path == "chat/confirm":                        # Yes / No on a skill or spell change the Fox prepared
        from dreadfox import confirmations
        it = confirmations.answer(str(body.get("id", "")), bool(body.get("yes")))
        return {"ok": True, "title": it["title"]}
    if path == "chat/showall":
        chat.show_all()
        return {"ok": True}
    if path in ("warden_chat", "warden_chat/clear", "warden_chat/showall"):
        from dreadfox import warden_chat as wc
        if path == "warden_chat":
            wc.send(str(body.get("text", "")))
        elif path == "warden_chat/clear":
            wc.clear_view()
        else:
            wc.show_all()
        return {"ok": True}
    if path == "run-loop":
        return {"ok": True, "message": actions.start_manual_loop(where="the browser")}
    if path == "pause":
        on = actions.set_paused(bool(body.get("on")))
        return {"ok": True, "paused": on}
    if path == "forge":
        return {"ok": actions.forge_now("started from the browser"), "message": "forge started"}
    if path == "hunt":
        syms = str(body.get("tickers", "")).replace(",", " ").split()
        return {"ok": True, "message": actions.hunt_now(str(body.get("mode", "missing")), syms)}
    if path in ("pack/export", "pack/import"):          # Control → Packs (dreadfox/pack.py)
        from dreadfox import pack
        return pack.export() if path == "pack/export" else pack.import_(str(body.get("src") or pack.RELEASE_URL))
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
        from dreadfox import control_panel as cp, sessions as sess_
        if sess not in sess_.runnable(cp.load().get("sessions", {})):
            raise ValueError("unknown session")
        if actions.running_session():
            raise ValueError("the Fox is already running")
        subprocess.Popen(["systemd-run", "--user", "--collect", f"--unit=dreadfox-{sess}-web-{int(time.time())}",
                          f"--working-directory={HERE.parent}", "--property=TimeoutStartSec=45min",
                          str(HERE / "run_fox.sh"), sess], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "message": f"'{sess}' run started"}
    if path.startswith("spells/"):                        # the user's review of a spell the Fox suggested
        from dreadfox import spells
        what = path[len("spells/"):]
        if what not in ("approve", "reject", "delete"):
            raise KeyError(path)
        return {"ok": True, "suggestion": spells.review(str(body.get("id", "")), what)}
    if path.startswith("skills/"):                        # the user's Confirm / Reject / on-off / order / delete
        from dreadfox import skills
        sid, what = str(body.get("id", "")), path[len("skills/"):]
        fn = {"confirm": lambda: skills.confirm(sid), "reject": lambda: skills.reject(sid),
              "on": lambda: skills.switch(sid, True), "off": lambda: skills.switch(sid, False),
              "up": lambda: skills.move(sid, -1), "down": lambda: skills.move(sid, 1),
              "delete": lambda: skills.delete(sid)}.get(what)
        if not fn:
            raise KeyError(path)
        return {"ok": True, "skill": fn()}
    if path == "brain/test":
        from dreadfox import brain
        ok, out = brain.test(str(body.get("role", "chat")))
        return {"ok": ok, "message": out}
    if path == "brain/account":
        from dreadfox import brain
        return {"ok": True, **brain.set_account(str(body.get("name")), by="user", why="switched in the browser app")}
    if path == "brain/logout":
        from dreadfox import brain
        return {"ok": True, "message": brain.logout(str(body.get("name")))}
    if path == "brain/login":
        from dreadfox import brain
        return {"ok": True, **brain.login_start(str(body.get("name")), open_browser=False)}
    if path == "brain/login/code":
        from dreadfox import brain
        return {"ok": True, **brain.login_code(str(body.get("id")), str(body.get("code", "")))}
    if path == "robinhood/login":                      # the password is passed on, never logged or returned
        from dreadfox import rh_link
        return {"ok": True, **rh_link.login_start(str(body.get("email") or ""), str(body.get("password") or ""),
                                                  by="browser app")}
    if path == "robinhood/login/code":
        from dreadfox import rh_link
        return {"ok": True, **rh_link.login_code(str(body.get("id")), str(body.get("code", "")))}
    if path == "robinhood/logout":
        from dreadfox import rh_link
        return rh_link.logout(by="browser app")
    if path == "vtrail/cancel":
        from rh_individual import vtrail
        v = vtrail.cancel(str(body["id"]), "cancelled by the user in the browser")
        chat.append("system", f"🛡 You cancelled the virtual trailing {v['side']} {v['qty']} {v['symbol']} "
                              f"({v['id']}) from the browser.", note=True)
        return {"ok": True}
    raise KeyError(path)


# ---------------- the desktop pages ----------------

def accounts_view() -> dict:
    from concurrent.futures import ThreadPoolExecutor
    from dreadfox import brain
    with ThreadPoolExecutor(2) as ex:
        st = dict(zip(brain.ACCOUNTS, ex.map(brain.account_status, brain.ACCOUNTS)))
    return {"active": brain.account_state(), "labels": brain.ACCOUNTS, "accounts": st,
            "auto_switch": bool(brain.cfg()["claude_account"].get("auto_switch"))}


def _job(name: str, fn, *a, **k) -> str:
    """Run fn in the background; returns a job id (poll /api/job?id=)."""
    import threading
    import uuid
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"id": jid, "name": name, "state": "running", "started": time.time()}

    def run():
        try:
            JOBS[jid].update(state="done", result=fn(*a, **k))
        except Exception as e:
            JOBS[jid].update(state="failed", error=f"{type(e).__name__}: {e}")
    threading.Thread(target=run, daemon=True).start()
    return jid


def scanner_view() -> dict:
    from dreadfox import balance, scanner, scalps
    b = scanner.load(max_age_min=30)
    pref, act = balance.load().get("targets") or {}, balance.actual()
    c = game.cfg()
    from dreadfox import signals
    w = signals.council_from_scanner(b["sectors"], {}, c.get("scanner", {}).get("reversal", {}).get("min_weight", 0.1))
    sectors = []
    for sec, r in b["sectors"].items():
        sectors.append({**{k: r.get(k) for k in ("rank", "state", "score", "rs20", "rs60", "uptrend_share",
                                                 "reversal_share", "mtf_rank", "tf", "delevered")},
                        "sector": sec, "icon": skin.element(c, sec).get("icon", ""),
                        "budget": (w.get(sec) or {}).get("weight"), "preferred": pref.get(sec), "actual": act.get(sec, 0)})
    qs = []
    if scalps.STATE_F.exists():
        q = json.loads(scalps.STATE_F.read_text())
        qs = [{"symbol": k, **{x: v.get(x) for x in ("sector", "hit_rate", "touches", "ready")}}
              for k, v in sorted(q.get("candidates", {}).items(), key=lambda kv: -(kv[1].get("hit_rate") or 0))]
    return {"ts": b.get("ts"), "benchmark": b.get("benchmark"), "stale": b.get("stale"), "sectors": sectors,
            "setups": b.get("setups", [])[:60], "quick_strikes": qs}


def battle_view(sym: str | None) -> dict:
    from dreadfox.battle import DEMO, DEMO_QUOTES, battle_from_book
    c = game.cfg()
    acct = _read(game.ACCOUNT, {})
    held = [p["symbol"] for p in acct.get("positions", [])]
    rest = sorted(c["assets"], key=lambda t: (c["assets"][t]["sectors"][0], t))
    tickers = held + [t for t in rest if t not in held]
    sym = (sym or (tickers[0] if tickers else "SPY")).upper()
    try:
        import rh_individual.broker as broker
        broker.login()
        book = broker.rh.get_pricebook_by_symbol(sym) or {}
        quote = (broker.rh.get_quotes(sym) or [None])[0]
        b = {**battle_from_book(sym, book, quote, c), "source": "live"}
    except Exception as e:
        k = next(iter(DEMO))
        b = {**battle_from_book(sym, DEMO[k], DEMO_QUOTES[k], c), "source": f"demo ({type(e).__name__})"}
    return {**b, "tickers": tickers}


def warden_view() -> dict:
    from dreadfox import gadgets, kinds, recipes, workshop
    from dreadfox import warden_study as ws
    sh = game.sync()["sheet"]
    st = _read(ws.STATUS, {"state": "idle", "detail": "no hunt yet"})
    notes = _read(gadgets.NOTES, {})
    d = gadgets.load()
    champs = gadgets.champions()
    order = {s_: i for i, s_ in enumerate(gadgets.STAGES)}
    items = []
    for k, a in sorted(d["assign"].items(), key=lambda kv: (order.get(kv[1]["stage"], 9), kv[1]["symbol"])):
        r = d["recipes"].get(a["gid"], {}).get("recipe", {})
        bt = a.get("backtest") or {}
        ev = ""
        if a["stage"] in ("candidate", "paper"):
            from dreadfox.staging_page import _assign_shortfall
            miss = _assign_shortfall(a, d)
            ev = "✓ qualifies" if not miss else f"missing: {miss}"
        elif a.get("crowned"):
            ev = f"crowned {str(a['crowned'].get('at', ''))[:10]}"
        items.append({"key": k, "gid": a["gid"], "symbol": a["symbol"], "stage": a["stage"],
                      "champion": champs.get(a["symbol"], {}).get("gid") == a["gid"],
                      "title": r.get("title") or r.get("name") or a["gid"], "icon": kinds.icon(r.get("kind"), "·"),
                      "kind": kinds.name_of(r.get("kind")), "score": (bt.get("full") or {}).get("score"),
                      "baseline": bt.get("baseline_score"), "oos": (bt.get("oos") or {}).get("score"),
                      "evidence": ev, "lore": r.get("lore", ""), "rules": recipes.describe(r) if r else ""})
    bps = workshop.blueprints()
    latest = max((b["day"] for b in bps), default=None)
    blue = []
    for b in sorted((b for b in bps if b["day"] == latest or b["status"] == "new"),
                    key=lambda b: (b["status"] != "new", not b.get("beats"), b["symbol"])):
        f = ((b.get("stats") or {}).get("strategy") or {}).get("full") or {}
        blue.append({"id": b["id"], "symbol": b["symbol"], "title": b.get("title"), "icon": kinds.icon(b.get("kind"), "·"),
                     "kind": kinds.name_of(b.get("kind")), "tf": b.get("tf"), "trades": b.get("trades"),
                     "oos_trades": b.get("oos_trades"), "ret": f.get("total_return_pct"), "bh": f.get("buy_hold_pct"),
                     "win": f.get("win_rate"), "avg": f.get("avg_trade_pct"), "dd": f.get("max_drawdown_pct"),
                     "score": b.get("score"), "champion_score": b.get("champion_score"), "beats": b.get("beats"),
                     "shortfall": b.get("shortfall"), "status": b["status"], "comment": b.get("comment", ""),
                     "indicators": recipes.indicator_summary(b["recipe"]),
                     "parts": [{"role": r_, "tf": t_, "rule": ru, "words": w_} for r_, t_, ru, w_ in recipes.parts(b["recipe"])]})
    w = sh.get("warden") or {}
    return {"status": st, "warden": {k: w.get(k) for k in ("level", "title", "xp")}, "summary": notes.get("summary", ""),
            "for_day": notes.get("for_day") or notes.get("date"), "items": items, "blueprints": blue,
            "forge": _read(ws.FORGE_STATUS, {}), "hall": [
                {**{k: v for k, v in e.items() if k != "recipe"}, "icon": kinds.icon(e.get("kind"), "·")}
                for e in workshop.hall(limit=1000)]}


def champions_view() -> dict:
    from dreadfox import gadgets, kinds
    from dreadfox.staging_page import challenger_rows
    c = game.cfg()
    d = gadgets.load()
    champs = gadgets.champions()
    ch = challenger_rows(d)
    rows = []
    for s_ in sorted({t for t, a in c["assets"].items() if a.get("enabled", True) and not a.get("unknown")} | set(champs)):
        cur = champs.get(s_) or {"gid": "classic"}
        a = d["assign"].get(gadgets.key(cur["gid"], s_)) if cur["gid"] != "classic" else None
        r = d["recipes"].get(cur["gid"], {}).get("recipe", {}) if a else {}
        cr = (a or {}).get("crowned") or {}
        waiting = [x for x in ch if x["symbol"] == s_]
        best = max(waiting, key=lambda x: (x["qualifies"], x.get("score") or -1e9), default=None)
        rows.append({"symbol": s_, "kind": kinds.name_of(kinds.kind_for(s_)), "gid": cur["gid"],
                     "name": (r.get("title") or cur["gid"]) if a else "Fox Classic",
                     "stage": (a or {}).get("stage", "default"), "crowned_at": str(cr.get("at", ""))[:10],
                     "by": cr.get("by", ""), "why": cr.get("why", ""), "waiting": len(waiting),
                     "best": (f"{best['title']}: " + ("QUALIFIES" if best["qualifies"] else best["missing"])) if best else ""})
    chal = [{k: x.get(k) for k in ("src", "symbol", "title", "kind", "tf", "from", "trades", "oos_trades", "ret", "bh",
                                   "score", "champ", "qualifies", "missing", "lore")} for x in ch]
    beat_by, mt, mo = gadgets.evidence_bar()
    return {"rows": rows, "challengers": chal, "bar": {"beat_by": beat_by, "min_trades": mt, "min_oos": mo, "by_tf": gadgets.bar_by_tf(),
                                                       "max_open_loss": gadgets.open_loss_limit()}}


def items_view() -> dict:
    """The 🗡 Enchanted Items page: every item the Fox forged and crowned, with an ON/off switch per ticker, plus the
    challengers waiting to be crowned (the owl's blueprints and forged items)."""
    from dreadfox import gadget_exec, gadgets, kinds
    from dreadfox.staging_page import challenger_rows
    c = game.cfg()
    d = gadgets.load()
    rt = gadgets.retest_all()                              # fresh every 30 minutes (under a second for all items)
    items = gadgets.catalog(d, gadget_exec.open_trades())
    for it in items:
        it["icon"], it["kind_name"] = kinds.icon(it.get("kind"), "✦"), kinds.name_of(it.get("kind"))
        it["rules"] = __import__("dreadfox.recipes", fromlist=["describe"]).describe(d["recipes"][it["gid"]]["recipe"])
    ch = challenger_rows(d)
    chal = [{k: x.get(k) for k in ("src", "symbol", "title", "kind", "tf", "from", "trades", "oos_trades", "ret", "bh",
                                   "score", "champ", "qualifies", "missing", "lore")} for x in ch]
    for x in chal:
        x["icon"] = kinds.icon(x.get("kind"), "·")
    universe = {t for t, a in c["assets"].items() if a.get("enabled", True) and not a.get("unknown")}
    on_syms = {t["symbol"] for it in items for t in it["tickers"] if t["on"]}
    beat_by, mt, mo = gadgets.evidence_bar()
    gl = gadgets.cfg()
    return {"items": items, "challengers": chal,
            "summary": {"items": len(items), "on": sum(it["on"] for it in items), "tickers_on": len(on_syms),
                        "classic": len(universe - on_syms), "open_trades": len(gadget_exec.open_trades()),
                        "pct_of_hp": gl["pct_of_hp"],
                        "paused": (HERE / "KILL").exists()},
            "retest_ts": rt.get("ts"), "bar": {"beat_by": beat_by, "min_trades": mt, "min_oos": mo, "by_tf": gadgets.bar_by_tf(), "max_open_loss": gadgets.open_loss_limit()},
            "forge": _read(__import__("dreadfox.warden_study", fromlist=["FORGE_STATUS"]).FORGE_STATUS, {})}


def workshop_view() -> dict:
    from dreadfox import evolve, workshop
    from dreadfox import warden_study as ws
    c = game.cfg()
    return {"events": workshop.events()[-120:][::-1],
            "lab": [{k: r.get(k) for k in ("id", "symbol", "families", "tf", "filters", "style", "score", "oos",
                                           "trades", "oos_trades", "champion_score", "beats", "rules", "by", "ts")}
                    for r in workshop.lab_runs()[:40]],
            "families": evolve.FAMILIES, "styles": evolve.STYLES, "tfs": __import__("dreadfox.recipes", fromlist=["TFS"]).TFS,
            "tickers": sorted(t for t, a in c["assets"].items() if a.get("enabled", True)),
            "status": _read(ws.STATUS, {}), "jobs": [j for j in JOBS.values() if j["name"].startswith("lab")][-5:]}


def _recipe_for(src: str, sym: str) -> tuple[dict, str]:
    from dreadfox import gadgets, workshop
    if "#" in src:                                         # a hall-of-fame entry: its own recipe, kept for good
        e = workshop.hall_entry(src)
        if not e:
            raise KeyError(src)
        return e["recipe"], e["title"]
    if src.startswith("B-"):
        b = next((x for x in workshop.blueprints() if x["id"] == src), None)
        if not b:
            raise KeyError(src)
        return b["recipe"], b.get("title") or src
    if src.startswith("G-"):
        r = gadgets.load()["recipes"][src]["recipe"]
        return r, r.get("title") or src
    if src.startswith("L-"):
        r = json.loads((workshop.LAB / f"{src}.json").read_text())["recipe"]
        return r, src
    r = gadgets.champion_recipe(sym)
    return r, r.get("title") or "Fox Classic"


def results_view(src: str, sym: str) -> dict:
    """Everything about a strategy's backtest on a ticker (the desktop's Results window)."""
    from dreadfox import backtest, workshop
    sym = sym.upper()
    recipe, title = _recipe_for(src, sym)
    data = backtest.data_for(sym)
    st = backtest.settings()
    try:
        m = backtest.run(recipe, data, start=backtest.WARMUP, oath=st["oath"], min_lock_pct=st["min_lock_pct"],
                         cost_bps=st["cost_bps"], keep_curve=True, hours=backtest.hours_of(recipe, st),
                         ext_cost_bps=st.get("ext_cost_bps", 0.0))
        s_ = workshop.stats(recipe, sym, data)
    except IndexError:
        raise ValueError(f"no stored price history for {sym} on {recipe.get('tf', '1d')} bars yet") from None
    curve = m.get("curve") or []
    first = backtest.WARMUP
    step = max(1, len(curve) // 600)                       # at most ~600 points for the browser
    idx = list(range(0, len(curve), step))
    if curve and idx[-1] != len(curve) - 1:
        idx.append(len(curve) - 1)
    pos = {i: n for n, i in enumerate(idx)}

    def near(i):
        return pos.get(i, min(range(len(idx)), key=lambda n: abs(idx[n] - i)) if idx else 0)
    marks = []
    for t in m["trade_list"]:
        marks += [{"i": near(t["i_in"] - first), "px": t["px_in"], "kind": "buy"},
                  {"i": near(t["i_out"] - first), "px": t["px_out"], "kind": "sell"}]
    if m.get("open_at"):
        marks.append({"i": near(m["open_at"]["i"] - first), "px": m["open_at"]["px"], "kind": "buy"})
    from dreadfox import recipes
    return {"symbol": sym, "src": src, "title": title, "tf": recipe.get("tf", "1d"), "rules": recipes.describe(recipe),
            "lore": recipe.get("lore", ""), "stats": s_, "champion_title": s_.get("champion_title"),
            "labels": [curve[i][0] for i in idx], "price": [curve[i][3] for i in idx],
            "strategy": [curve[i][1] for i in idx], "buyhold": [curve[i][2] for i in idx], "marks": marks,
            "trades": [{k: t.get(k) for k in ("in", "out", "px_in", "px_out", "ret_pct", "bars", "why")}
                       for t in m["trade_list"]][::-1], "open": m.get("open")}


def inventory_view() -> dict:
    from dreadfox import acquired, gadgets, gadget_exec
    c = game.cfg()
    out = game.sync()
    sh, lim = out["sheet"], out["limits"]
    acct = sh.get("account") or {"positions": [], "cash": 0}
    lots = acquired.fox_lots()
    d, ot = gadgets.load(), gadget_exec.open_trades()
    slots = {}
    for k, meta in c.get("slots", {}).items():
        if k.startswith("_"):
            continue
        sw = lim.get("slots", {}).get(k, {})
        slots[k] = {"label": meta.get("label", k), "role": meta.get("role", ""), "cap": game.slot_capacity(k, sh["level"], c),
                    "items": [], "weight": sw.get("weight"), "total_cap": sw.get("total_cap"), "item_cap": sw.get("item_cap"),
                    "overweight": sw.get("overweight"), "heavy": sw.get("heavy") or []}
    for p in acct.get("positions", []):
        info = game.asset_info(p["symbol"], c)
        q, px, cost = float(p["qty"]), float(p["price"]), float(p.get("avg_cost") or 0)
        a = acquired.acquisition(p["symbol"], q, lots)
        slots.setdefault(info["slot"], {"label": info["slot"], "role": "", "cap": None, "items": []})["items"].append({
            "symbol": p["symbol"], "qty": q, "value": round(q * px, 2), "pnl": round((px - cost) * q, 2),
            "icon": info.get("element_icon", ""), "acquired": a.get("label", ""), "master": a.get("master"),
            "governing": acquired.governing(p["symbol"], d, ot), "key": acquired.governing_key(p["symbol"], d, ot)})
    arrows = {}
    try:                                                   # the cached daily trend, as on the desktop: ⇈ ↑ ↘ ↓
        from dreadfox import indicators
        cache = json.loads(indicators.CACHE.read_text()) if indicators.CACHE.exists() else {}
        for sym_, ent in cache.items():
            th = indicators.trend_health(ent["bars"], c.get("patience", {}))
            if th:
                arrows[sym_] = indicators.ARROW[th["trend"]]
    except Exception:
        pass
    for sl in slots.values():
        sl["locked"] = sl.get("cap") == 0
        for it in sl["items"]:
            it["arrow"] = arrows.get(it["symbol"], "")
    watch = [t for t in lim.get("allowlist", []) if t not in {p["symbol"] for p in acct.get("positions", [])}]
    return {"level": sh["level"], "title": sh["title"], "hp": sh["hp"], "slots": slots,
            "active": [{"name": n, "tickers": t, "key": k} for n, t, k in acquired.active_strategies()],
            "mana": game.mana_of(acct)[0], "cash": acct.get("cash"), "scouting": len(watch),
            "scout_sectors": len({game.asset_info(t, c)["sector"] for t in watch}),
            "purse_label": c.get("iron_purse", {}).get("label", "Iron Purse"),
            "oath": bool(c.get("iron_purse", {}).get("enabled")), "portrait": f"portrait_{sh['health']}",
            "layout": {k: list(v) for k, v in __import__("dreadfox.control_panel", fromlist=["x"]).Inventory.LAYOUT.items()}}


def item_action(body: dict) -> dict:
    from dreadfox import gadget_exec, gadgets, workshop
    a, src, sym = body.get("action"), str(body.get("src", "")), str(body.get("symbol", "")).upper()
    why = str(body.get("why") or f"{a} by the user in the browser app")
    if a == "crown":
        return {"ok": True, "message": workshop.crown(src, sym, why, by="user", force=bool(body.get("force")))}
    if a == "retest":
        r = gadgets.retest_all(force=True)
        return {"ok": True, "message": f"re-tested {len(r['rows'])} item/ticker pairs"}
    if a in ("item_on", "item_off"):
        r = gadgets.switch_item(src, a == "item_on", why, by="user", replace=bool(body.get("replace")))
        t = gadgets.title(src)
        msg = (f"{t}: turned {'ON' if a == 'item_on' else 'OFF'} for {', '.join(r['changed'])}" if r["changed"]
               else f"{t}: nothing changed")
        if r["skipped"]:
            msg += "; not changed: " + "; ".join(f"{x['symbol']} ({x['why']})" for x in r["skipped"])
        return {"ok": True, "message": msg, **r}
    if a == "deploy":
        gadgets.deploy(src, sym, why, by="user", replace=bool(body.get("replace")))
    elif a == "recall":
        gadgets.recall(src, sym, why, by="user")
    elif a == "retire":
        gadgets.retire(src, sym, why, by="user")
    elif a == "takeover":
        return {"ok": True, "message": gadget_exec.takeover(src, sym, why, by="user")}
    else:
        raise ValueError(f"unknown item action {a}")
    return {"ok": True, "message": {"deploy": f"{gadgets.title(src)} is ON for {sym}: the item watcher trades it",
                                    "recall": f"{gadgets.title(src)} is OFF for {sym} (an open trade still exits by its rules)",
                                    "retire": f"{gadgets.title(src)} retired on {sym}"}[a]}


# ---------------- HTTP ----------------

class Handler(BaseHTTPRequestHandler):
    server_version = "DreadFox"

    def log_message(self, *a):
        pass

    def _allowed(self) -> bool:
        return True                                      # Cloudflare Access / the IP rules decide who reaches us

    def _send(self, code: int, body, ctype="application/json; charset=utf-8", cache: str = "no-store"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(data)))
        self.send_header("cache-control", cache)
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("referrer-policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, to: str):
        self.send_response(301)
        self.send_header("location", to)
        self.send_header("content-length", "0")
        self.end_headers()

    def do_GET(self):
        from urllib.parse import parse_qs, unquote, urlparse
        u = urlparse(self.path)
        path, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
        if path.startswith("/m/") or path == "/m":                # old phone links
            return self._redirect("/" + (path[3:] if path.startswith("/m/") else ""))
        try:
            if path in ("/", "/index.html"):
                return self._send(200, index_html(), "text/html; charset=utf-8")
            if path.startswith("/static/"):
                f = (STATIC / path[len("/static/"):]).resolve()
                if STATIC.resolve() not in f.parents or not f.is_file():
                    return self._send(404, {"error": "not found"})
                ctype = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml", ".png": "image/png", ".webp": "image/webp"}.get(f.suffix, "application/octet-stream")
                return self._send(200, skin_static(f.name, f.read_bytes()), ctype + "; charset=utf-8", cache="no-cache")
            if path in ("/favicon.ico", "/favicon.png"):
                return self._send(200, skin.icon().read_bytes(), "image/png", cache="no-cache")
            if path.startswith("/battle/") and path.endswith(".png"):
                data = battle_png(path[len("/battle/"):-len(".png")])
                if data is None:
                    return self._send(404, {"error": "no such art"})
                return self._send(200, data, "image/png", cache="private, max-age=604800")
            if path.startswith("/still/") and path.endswith(".png"):
                data = still_png(path[len("/still/"):-len(".png")], int(q.get("h", "300") or 300), q.get("s"))
                if data is None:
                    return self._send(404, {"error": "no such sprite"})
                return self._send(200, data, "image/png", cache="private, max-age=3600")
            if path.startswith("/anim/") and path.endswith(".webp"):
                data = anim_bytes(path[len("/anim/"):-len(".webp")], q.get("s"))
                if data is None:
                    return self._send(404, {"error": "no such animation"})
                return self._send(200, data, "image/webp", cache="private, max-age=604800")
            api = {
                "/api/state": lambda: state(), "/api/chat": lambda: chat_view(),
                "/api/warden_chat": lambda: warden_chat_view(),
                "/api/balance": lambda: __import__("dreadfox.balance", fromlist=["view"]).view(),
                "/api/champions": lambda: champions_view(), "/api/items": lambda: items_view(), "/api/inventory": lambda: inventory_view(),
                "/api/settings": lambda: settings_model(), "/api/scanner": lambda: scanner_view(),
                "/api/battle": lambda: battle_view(q.get("sym")), "/api/warden": lambda: warden_view(),
                "/api/workshop": lambda: workshop_view(),
                "/api/active_items": lambda: {"items": __import__("dreadfox.item_chart", fromlist=["active"]).active()},
                "/api/item_chart": lambda: __import__("dreadfox.item_chart", fromlist=["chart"]).chart(
                    q.get("gid", ""), q.get("sym", ""), int(q.get("n", "240") or 240)),
                "/api/results": lambda: results_view(q.get("src", "champion"), q.get("sym", "")),
                "/api/news": lambda: __import__("dreadfox.news", fromlist=["view"]).view(
                    limit=200, symbol=(q.get("sym") or "").upper() or None),
                "/api/treasure": lambda: __import__("dreadfox.treasure", fromlist=["chart"]).chart(
                    q.get("sym", ""), q.get("tf", "1d")),
                "/api/treasure_status": lambda: __import__("dreadfox.treasure", fromlist=["status"]).status(
                    q.get("sym", ""), q.get("tf", "1d")),
                "/api/job": lambda: JOBS.get(q.get("id", ""), {"state": "unknown"}),
                "/api/hunt_pending": lambda: __import__("dreadfox.warden_study", fromlist=["pending"]).pending(),
                "/api/accounts": lambda: accounts_view(),
                "/api/pack": lambda: __import__("dreadfox.pack", fromlist=["build"]).build(),   # Packs: download
                "/api/robinhood": lambda: __import__("dreadfox.rh_link", fromlist=["info"]).info(),
                "/api/setup": lambda: __import__("dreadfox.first_setup", fromlist=["status"]).status(),
                "/api/robinhood/login": lambda: __import__("dreadfox.rh_link", fromlist=["login_poll"]).login_poll(
                    q.get("id", "")),
                "/api/login": lambda: __import__("dreadfox.brain", fromlist=["login_poll"]).login_poll(q.get("id", "")),
                "/api/explain": lambda: {"text": __import__("dreadfox.acquired", fromlist=["explain"]).explain(
                    unquote(q.get("key", "classic")), unquote(q.get("sym", "")) or None)},
            }
            if path == "/api/models":
                from dreadfox import brain
                prov = q.get("provider", "claude")
                try:
                    return self._send(200, {"models": brain.list_models(prov)})
                except Exception:
                    return self._send(200, {"models": [], "error": brain.not_reachable_hint(prov, brain.local_url(prov))})
            if path in api:
                return self._send(200, api[path]())
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        if self.headers.get("X-Fox") != "1":
            return self._send(403, {"error": "missing X-Fox header"})
        path = self.path.split("?")[0]
        if path.startswith("/m/api/"):
            path = path[2:]
        if not path.startswith("/api/"):
            return self._send(404, {"error": "not found"})
        try:
            n = min(int(self.headers.get("content-length") or 0), 400000)   # a long pasted spec (JSON-escaped)
            body = json.loads(self.rfile.read(n) or b"{}")
            name = path[len("/api/"):]
            if name == "skin":                                  # Control → Look (and the first-start chooser)
                return self._send(200, {"ok": True, "skin": skin.choose(body.get("skin", ""))})
            if name == "item":
                return self._send(200, item_action(body))
            if name == "news/sweep":
                from dreadfox import news
                return self._send(200, {"ok": True, "job": _job("news sweep", lambda: news.sweep()["stats"])})
            if name == "scanner/rescan":
                from dreadfox import scanner
                return self._send(200, {"ok": True, "job": _job("rescan", lambda: bool(scanner.scan()))})
            if name == "workshop/evolve":
                from dreadfox import workshop
                return self._send(200, {"ok": True, "job": _job(
                    "lab evolve", workshop.lab_evolve, body["symbol"].upper(), list(body["families"]), body.get("tf", "1d"),
                    list(body.get("filters") or []), body.get("style", "free"), "user")})
            if name == "workshop/tune":
                from dreadfox import workshop
                return self._send(200, {"ok": True, "job": _job("lab tune", workshop.lab_tune, body["symbol"].upper(),
                                                               by="user")})
            if name.startswith("treasure/"):
                from dreadfox import treasure
                sym, tf = body["symbol"].upper(), body.get("tf", "1d")
                if name == "treasure/marks":
                    m = treasure.save_marks(sym, tf, body.get("buys") or [], body.get("sells") or [])
                    return self._send(200, {"ok": True, **m, "live": treasure.live(sym, tf, m["buys"], m["sells"],
                                                                                    int(body.get("tol", 2)))})
                if name == "treasure/search":
                    return self._send(200, treasure.start(sym, tf, float(body.get("budget") or 60), int(body.get("tol", 2))))
                if name == "treasure/save":
                    rec = treasure.save(sym, tf, int(body["rank"]))
                    return self._send(200, {"ok": True, "id": rec["id"], "message": treasure.saved_message(rec)})
            if name == "workshop/handin":
                from dreadfox import kinds, workshop
                rec = json.loads((workshop.LAB / f"{body['lab_id']}.json").read_text())
                msg = workshop.lab_hand_in(body["lab_id"], body["title"], kinds.kind_for(rec["symbol"]), body.get("lore", ""))
                return self._send(200, {"ok": True, "message": msg})
            return self._send(200, act(name, body))
        except KeyError as e:
            return self._send(404, {"error": f"unknown action {e}"})
        except Exception as e:
            return self._send(400, {"error": f"{e}"})


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=6090)
    a = ap.parse_args(argv)
    def warm():                                          # make the browser copies of the sprites ahead of time
        for f in sorted(ANIM.glob("*.webp")):
            try:
                anim_bytes(f.stem)
            except Exception:
                pass
    import threading
    threading.Thread(target=warm, daemon=True, name="sprites").start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    print(f"Dread Fox in the browser: http://127.0.0.1:{a.port}/", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
