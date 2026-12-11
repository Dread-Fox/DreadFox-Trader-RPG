"""Dread Fox game engine: journal -> character sheet -> limits.

The journal (journal.jsonl) is the single source of truth. HP, XP, level,
health state and the unlocked hunting grounds are all *computed* from it here;
nothing the agent writes elsewhere can change them.

Journal events (append-only, written only through the functions below):
  run           {date}                                  one per daily run
  open          {trade_id, symbol, sector, qty, entry, stop}
  close         {trade_id, exit, reason, rule_breaks: [..]}
  violation     {detail}                                rule break outside a trade
  level_up      {level, add_grounds: {sector: [tickers]}, approved_by: "user"}
"""
import argparse
import fcntl
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from dreadfox import skin

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
JOURNAL = HERE / "journal.jsonl"
STATE = HERE / "state"
DEFAULTS = HERE / "defaults"
# Each install's own settings, skills and tickers (not in git; the repo ships blank ones in dreadfox/defaults/,
# copied here the first time; someone else's spells, skills and items come in a pack: dreadfox/pack.py).
OWN_FILES = ("config.json", "skills.json", "universe.csv", "spell_suggestions.json")


def ensure_files() -> list:
    """Copy each missing per-install file from dreadfox/defaults/ (a new install). Returns the names copied."""
    import shutil
    made = []
    for name in OWN_FILES:
        if not (HERE / name).exists() and (DEFAULTS / name).exists():
            shutil.copyfile(DEFAULTS / name, HERE / name)
            made.append(name)
    return made


ensure_files()


def cfg() -> dict:
    return json.loads(CONFIG.read_text())


def read_journal(path: Path = JOURNAL) -> list:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def append(event: str, path: Path = JOURNAL, **data) -> dict:
    rec = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, **data}
    with path.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


# ---------------- computation ----------------

def threshold(level: int, c: dict) -> float:
    """Realized capital needed to reach `level`. L1 = 0, L2 = first_threshold,
    then each step grows by step_growth (2000, 3000, 4500, ... with defaults)."""
    if level <= 1:
        return 0.0
    lc = c["level_curve"]
    t, step = float(lc["first_threshold"]), float(lc["first_threshold"]) - float(c["start_hp"])
    for _ in range(level - 2):
        step *= lc["step_growth"]
        t += step
    return round(t, 2)


def capital_level(capital: float, c: dict, buffer_pct: float = 0.0) -> int:
    lvl = 1
    while capital >= threshold(lvl + 1, c) * (1 - buffer_pct / 100):
        lvl += 1
    return lvl


def level_row(level: int, c: dict) -> dict:
    rows = c["levels"]
    if level <= len(rows):
        return rows[level - 1]
    top = rows[-1]
    return {**top, "level": level, "title": f"{top['title']} +{level - len(rows)}"}


def compute(events: list, c: dict, account: dict | None = None, stored_peak: float | None = None) -> dict:
    """account (live mode): {"total_value", "cash", "positions": [{symbol, qty, avg_cost, price}]}.
    When given, HP = the real account value and all its positions are the Fox's positions."""
    hp = peak = float(c["start_hp"])
    xp = 0
    level = 1
    grounds = {k: list(v) for k, v in c["starting_grounds"].items()}
    opens, open_now = {}, {}
    vetoes, warden_xp = {}, 0
    closed = []                      # closed trades at the current level
    lvl_peak, lvl_max_dd = hp, 0.0
    lvl_days, lvl_breaks = set(), 0
    xc = c["xp"]

    for e in events:
        ev = e["event"]
        if ev == "run":
            lvl_days.add(e.get("date") or e["ts"][:10])
        elif ev == "open":
            opens[e["trade_id"]] = e
            open_now[e["trade_id"]] = e
        elif ev == "close":
            o = opens.get(e["trade_id"])
            if not o:
                continue
            open_now.pop(e["trade_id"], None)
            pnl = (float(e["exit"]) - float(o["entry"])) * float(o["qty"])
            stop_ref = o.get("stop") or float(o["entry"]) * (1 - c["strategy"]["initial_stop_pct"] / 100)
            risk = (float(o["entry"]) - float(stop_ref)) * float(o["qty"])
            r = pnl / risk if risk > 0 else 0.0
            breaks = e.get("rule_breaks") or []
            hp += pnl
            peak = max(peak, hp)
            lvl_peak = max(lvl_peak, hp)
            lvl_max_dd = max(lvl_max_dd, (lvl_peak - hp) / lvl_peak * 100)
            if breaks:
                xp += xc["rule_break"] * len(breaks)
                lvl_breaks += len(breaks)
            else:
                if r >= -1.15:              # no clean-trade XP for losses blown past the stop
                    xp += xc["clean_trade"]
                rc = max(-xc["r_clip"], min(xc["r_clip"], r))
                xp += round(xc["per_r"] * rc) if r > 0 else 0
                if -1.15 <= r < 0:          # stopped out as planned
                    xp += xc["disciplined_stop"]
            closed.append({"trade_id": e["trade_id"], "symbol": o["symbol"], "r": round(r, 2),
                           "pnl": round(pnl, 2), "rule_breaks": breaks})
        elif ev == "veto":
            vetoes[e["veto_id"]] = {**e, "verdict": "pending"}
        elif ev == "veto_judged" and e.get("veto_id") in vetoes:
            v = e["verdict"]
            vetoes[e["veto_id"]]["verdict"] = v
            ww = c.get("warden", {})
            warden_xp += {"right": ww.get("xp_correct_veto", 5), "wrong": ww.get("xp_wrong_veto", -5)}.get(
                v, ww.get("xp_neutral_veto", 0))
        elif ev == "gadget_graduated" and e.get("blueprint"):   # a gadget built on the Warden's blueprint was kept
            warden_xp += c.get("warden", {}).get("xp_gadget_graduated", 10)
        elif ev == "gadget_retired" and e.get("was") == "live":
            warden_xp += c.get("warden", {}).get("xp_gadget_retired_live", -5)
        elif ev == "violation":
            xp += xc["rule_break"]
            lvl_breaks += 1
        elif ev == "level_up" and e.get("approved_by") in ("user", "user_setting"):
            level = int(e["level"])
            for sct, t in (e.get("add_grounds") or {}).items():
                grounds.setdefault(sct, [])
                grounds[sct] += [x for x in t if x not in grounds[sct]]
            closed, lvl_days, lvl_breaks = [], set(), 0
            lvl_peak, lvl_max_dd = hp, 0.0

    if account is not None:                       # live: the real account is the Fox's HP
        hp = float(account["total_value"])
        peak = max(hp, float(stored_peak or 0), float(c["start_hp"]))
    dd = (peak - hp) / peak * 100 if peak else 0.0
    h = c["health"]
    health = "critical" if dd >= h["critical_drawdown_pct"] else \
             "wounded" if dd >= h["wounded_drawdown_pct"] else "healthy"

    # approved level can only be held while capital stays within the buffer of its threshold
    approved = level
    held = min(approved, capital_level(hp, c, c["level_curve"]["demotion_buffer_pct"]))
    earned = capital_level(hp, c)
    nxt = approved + 1
    gates = c["promotion_gates"]
    checks = {
        "capital": [round(hp, 2), threshold(nxt, c), hp >= threshold(nxt, c)],
        "closed_trades_at_level": [len(closed), gates["min_closed_trades_at_level"],
                                   len(closed) >= gates["min_closed_trades_at_level"]],
        "rule_breaks_at_level": [lvl_breaks, gates["max_rule_breaks_at_level"],
                                 lvl_breaks <= gates["max_rule_breaks_at_level"]],
        "healthy": [health, "healthy", health == "healthy" or not gates["require_healthy"]],
    }
    lv = level_row(held, c)
    return {
        "level": held, "approved_level": approved, "earned_level": earned,
        "demoted": held < approved, "title": lv["title"],
        "hp": round(hp, 2), "peak_hp": round(peak, 2), "next_level_at": threshold(nxt, c),
        "drawdown_pct": round(dd, 2), "health": health, "xp": xp, "grounds": grounds,
        "open_trades": list(open_now.values()), "closed_at_level": closed,
        "account": account,
        "promotion_checks": checks,
        "promotion_ready": all(v[2] for v in checks.values()),
        "warden": _warden_sheet(vetoes, warden_xp, c),
    }


def _warden_sheet(vetoes: dict, xp: int, c: dict) -> dict:
    from dreadfox import signals
    rec = {k: sum(1 for v in vetoes.values() if v["verdict"] == k) for k in ("right", "wrong", "neutral", "pending")}
    return {"xp": xp, **signals.warden_level(max(xp, 0), c.get("warden", {})), "record": rec,
            "recent": sorted(vetoes.values(), key=lambda v: v["ts"])[-5:]}


def asset_info(sym: str, c: dict) -> dict:
    """Sector, item type, slot and element of a ticker (config.assets; else the classifier cache)."""
    sym = sym.upper()
    a = c.get("assets", {}).get(sym)
    if a is None:
        cache_f = STATE / "classify_cache.json"
        k = {}
        if cache_f.exists():
            f = json.loads(cache_f.read_text()).get(sym, {}).get("f")
            if f:
                from dreadfox import classify
                k = classify.classify(sym, f, c)
        a = {"sectors": [k.get("sector", "Unclassified")], "item_type": k.get("item_type"), "unknown": True}
    sector = (a.get("sectors") or ["Unclassified"])[0]
    it = a.get("item_type")
    slot = c.get("item_types", {}).get(it, {}).get("slot", "backpack") if it else "backpack"
    els = c.get("elements", {})
    el = els.get(sector) or els.get(sector.split(" - ")[0]) or els.get("Unclassified", {"name": "Mundane", "icon": "·"})
    k = sector if sector in els else (sector.split(" - ")[0] if sector.split(" - ")[0] in els else "Unclassified")
    el = skin.element({"elements": {k: el}}, k)       # the chosen skin's element name and icon (config keeps DreadFox's)
    return {"symbol": sym, "sector": sector, "item_type": it, "slot": slot, "element": el.get("name"),
            "element_icon": el.get("icon"), "element_color": el.get("color"),
            "leveraged": bool(a.get("leveraged")), "inverse": bool(a.get("inverse")),
            "enabled": bool(a.get("enabled", True)) and not a.get("unknown"), "unknown": bool(a.get("unknown"))}


def slot_capacity(slot: str, level: int, c: dict):
    caps = c.get("slots", {}).get(slot, {}).get("capacity_by_level")
    if not caps:
        return None                                   # backpack: unlimited, never equipped
    return caps[min(level, len(caps)) - 1]


def exposure_ceiling(acct: dict | None, c: dict) -> float:
    """Dollars the account may have invested: equity x exposure.max_total_invested_pct."""
    if not acct:
        return 0.0
    eq = float(acct.get("cash", 0)) + sum(float(p["qty"]) * float(p["price"]) for p in acct.get("positions", []))
    return max(0.0, eq) * float(c.get("exposure", {}).get("max_total_invested_pct", 100.0)) / 100


def slot_usage(held_symbols: list, level: int, c: dict, acct: dict | None = None) -> dict:
    """{slot: {label, cap, used, items, full, encumbered, weights...}} for the Fox's current holdings.
    With the account: each holding's value (weight) against the slot's weight limits (% of the exposure ceiling)."""
    out = {}
    for slot, meta in c.get("slots", {}).items():
        if slot.startswith("_"):
            continue
        out[slot] = {"label": meta.get("label", slot), "role": meta.get("role", ""),
                     "cap": slot_capacity(slot, level, c), "used": 0, "items": []}
    out.setdefault("backpack", {"label": "Backpack", "role": "unclassified", "cap": None, "used": 0, "items": []})
    for sym in held_symbols:
        info = asset_info(sym, c)
        b = out.setdefault(info["slot"], {"label": info["slot"], "role": "", "cap": None, "used": 0, "items": []})
        b["used"] += 1
        b["items"].append(sym)
    ceiling = exposure_ceiling(acct, c)
    values = {p["symbol"]: float(p["qty"]) * float(p["price"]) for p in (acct or {}).get("positions", [])}
    for slot, b in out.items():
        b["full"] = b["cap"] is not None and b["used"] >= b["cap"]
        b["encumbered"] = b["cap"] is not None and b["used"] > b["cap"]
        meta = c.get("slots", {}).get(slot, {})
        if ceiling and (meta.get("max_item_pct_of_ceiling") or meta.get("max_total_pct_of_ceiling")):
            item_cap = ceiling * float(meta.get("max_item_pct_of_ceiling", 100)) / 100
            total_cap = ceiling * float(meta.get("max_total_pct_of_ceiling", 100)) / 100
            weight = sum(values.get(x, 0.0) for x in b["items"])
            b.update(ceiling=round(ceiling, 2), item_cap=round(item_cap, 2), total_cap=round(total_cap, 2),
                     weight=round(weight, 2), values={x: round(values.get(x, 0.0), 2) for x in b["items"]},
                     heavy=sorted(x for x in b["items"] if values.get(x, 0.0) > item_cap),
                     overweight=weight > total_cap)
            b["encumbered"] = b["encumbered"] or b["overweight"] or bool(b["heavy"])
    return out


def limits_for(sheet: dict, c: dict) -> dict:
    s = c["sizing"]
    mult = {"healthy": 1.0, "wounded": s["wounded_multiplier"], "critical": 0.0}[sheet["health"]]
    tickers = sorted(t for t, a in c.get("assets", {}).items() if a.get("enabled", True))
    acct = sheet.get("account") or {}
    held = [p["symbol"] for p in acct.get("positions", [])]
    slots = slot_usage(held, sheet["level"], c, acct)
    ip = c.get("iron_purse", {})
    return {
        "mode": c["mode"],
        "trading_allowed": sheet["health"] != "critical",
        "allowlist": tickers,
        "max_dollars_per_order": round(sheet["hp"] * s["position_pct_of_hp"] / 100 * mult, 2),
        "max_total_invested_pct": c.get("exposure", {}).get("max_total_invested_pct", 100.0),
        "asset_slots": {t: asset_info(t, c)["slot"] for t in set(tickers) | set(held)},
        "slots": {k: {x: v[x] for x in ("cap", "used", "full", "encumbered", "items", "item_cap", "total_cap",
                                         "weight", "values", "heavy", "overweight") if x in v}
                  for k, v in slots.items()},
        "encumbered": sorted(k for k, v in slots.items() if v["encumbered"]),
        "iron_purse": bool(ip.get("enabled", False)),
    }


BLUE, GOLD, RED, DIM, RESET = "\033[34m", "\033[33m", "\033[31m", "\033[2m", "\033[0m"
GREEN = "\033[32m"


def _split_segments(n: int, parts: list) -> list:
    """Split n segments across values (largest remainder); any nonzero part gets ≥1 segment."""
    total = sum(parts)
    if n <= 0 or total <= 0:
        return [0] * len(parts)
    raw = [n * v / total for v in parts]
    seg = [int(r) for r in raw]
    for i in sorted(range(len(parts)), key=lambda i: raw[i] - seg[i], reverse=True)[: n - sum(seg)]:
        seg[i] += 1
    for i, v in enumerate(parts):                 # every held bucket stays visible
        if v > 0 and seg[i] == 0:
            j = max(range(len(seg)), key=lambda k: seg[k])
            if seg[j] > 1:
                seg[j] -= 1
                seg[i] = 1
    return seg


def health_bar(sheet: dict, start_hp: float, prices: dict | None = None,
               segments: int = 40, color: bool = True, **_ignored) -> dict:
    """Classic RPG bars, fixed width (`segments` blocks each).
    HP bar:   filled = HP / peak HP; the filled part is split green (cash) · gold (positions at a gain)
              · red (positions at a loss); the missing part is damage (drawdown from peak).
    Mana bar: filled = buying power / (buying power + invested value): the share of spending power
              (cash + margin) still unused. Buying drains it, selling refills it."""
    prices = prices or {}
    acct = sheet.get("account")
    if acct is not None:
        holdings = [(p["symbol"], float(p["qty"]), float(p["avg_cost"]),
                     float(prices.get(p["symbol"], p["price"]))) for p in acct["positions"]]
        cash = float(acct["cash"])
    else:
        holdings = [(t["symbol"], float(t["qty"]), float(t["entry"]),
                     float(prices.get(t["symbol"], t["entry"]))) for t in sheet["open_trades"]]
        cash = sheet["hp"] - sum(q * c for _, q, c, _ in holdings)
    gain_val = gain_pnl = loss_val = loss_pnl = 0.0
    for _, q, c, px in holdings:
        pnl = q * (px - c)
        if pnl >= 0:
            gain_val += q * px
            gain_pnl += pnl
        else:
            loss_val += q * px
            loss_pnl += pnl
    mkt = gain_val + loss_val
    equity = cash + mkt
    peak = max(float(sheet.get("peak_hp") or 0), equity, 1e-9)
    filled = max(0, min(segments, round(segments * equity / peak))) if equity > 0 else 0
    if equity > 0 and filled == 0:
        filled = 1
    n_cash, n_gold, n_red = _split_segments(filled, [max(cash, 0.0), gain_val, loss_val])
    n_dmg = segments - filled
    bar = (f"{GREEN}{'█' * n_cash}{GOLD}{'█' * n_gold}{RED}{'█' * n_red}{DIM}{'░' * n_dmg}{RESET}" if color else
           "#" * n_cash + "+" * n_gold + "-" * n_red + "." * n_dmg)
    mana = peak_mana = None
    n_mana = 0
    m_val, m_ts, m_est = mana_of(acct)
    if m_val is not None:
        mana = m_val
        # mana capacity = spending power still free + what is already spent in positions,
        # so the bar empties as cash and margin get used (full = nothing invested)
        peak_mana = max(mana + mkt, 1e-9)
        n_mana = max(0, min(segments, round(segments * mana / peak_mana)))
        if mana > 0 and n_mana == 0:
            n_mana = 1
    return {"bar": bar, "segments": segments, "filled": filled, "seg_cash": n_cash, "seg_gold": n_gold,
            "seg_red": n_red, "seg_damage": n_dmg, "peak_hp": round(peak, 2),
            "cash": round(cash, 2), "invested_value": round(mkt, 2),
            "gain_value": round(gain_val, 2), "gain_pnl": round(gain_pnl, 2),
            "loss_value": round(loss_val, 2), "loss_pnl": round(loss_pnl, 2),
            "unrealized": round(gain_pnl + loss_pnl, 2), "equity": round(equity, 2),
            "mana": mana, "peak_mana": round(peak_mana, 2) if peak_mana else None, "mana_segments": n_mana,
            "mana_ts": m_ts, "mana_estimate": m_est,
            "borrowed": round(max(0.0, -cash), 2)}


def mana_of(acct: dict | None) -> tuple:
    """What the screens show as mana: (value, as-of ts, is_estimate). The live poller's estimate of the Robinhood
    app's buying power when it is newer than the Fox's last exact connector reading, else that reading."""
    if not acct:
        return None, None, False
    exact, ets = acct.get("buying_power"), acct.get("buying_power_ts") or ""
    live, lts = acct.get("buying_power_live"), acct.get("buying_power_live_ts") or ""
    if live is not None and lts > ets:
        return max(0.0, float(live)), lts, True
    if exact is not None:
        return max(0.0, float(exact)), ets or None, False
    return None, None, False


def status_line(sheet: dict, start_hp: float = 1000, prices: dict | None = None, color: bool = True) -> str:
    eye = {"healthy": "amber", "wounded": "red", "critical": "dim"}[sheet["health"]]
    held = [p["symbol"] for p in (sheet.get("account") or {}).get("positions", [])]
    grounds = ", ".join(held) or "none held"
    pc = sheet["promotion_checks"]
    hb = health_bar(sheet, start_hp, prices, color=color)
    inv = (f" · gold ${hb['gain_value']:,.0f} ({hb['gain_pnl']:+,.0f}) · red ${hb['loss_value']:,.0f} "
           f"({hb['loss_pnl']:+,.0f})" if hb["invested_value"] else "")
    return (f"Dread Fox · Lv{sheet['level']} {sheet['title']} · [{hb['bar']}] HP ${hb['equity']:,.0f} "
            f"(cash ${hb['cash']:,.0f}{inv}) · {sheet['health']}, eyes {eye} · XP {sheet['xp']} · "
            f"Holdings: {grounds} · Next level at ${sheet['next_level_at']:,.0f}"
            + (" · DEMOTED (capital fell below level)" if sheet["demoted"] else "")
            + (" · PROMOTION READY (awaiting your approval)" if sheet["promotion_ready"] else ""))


ACCOUNT = STATE / "account.json"
PEAK = STATE / "peak.json"


def write_atomic(path: Path, text: str):
    """Replace a file in one step (temp file + rename): a reader never sees half a write, and two writers can't
    leave one's tail after the other's end (on 2026-12-01 that broke account.json and five pages of the app)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def write_account(snapshot: dict) -> dict:
    """Validate and store a live account snapshot (from the Robinhood connector)."""
    pos = snapshot.get("positions", [])
    for p in pos:
        if float(p["qty"]) <= 0 or float(p["price"]) <= 0 or float(p["avg_cost"]) < 0:
            raise ValueError(f"bad position {p}")
    cash = float(snapshot["cash"])
    total = cash + sum(float(p["qty"]) * float(p["price"]) for p in pos)
    snap = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "account": snapshot.get("account", ""), "cash": round(cash, 2),
            "positions": pos, "total_value": round(total, 2)}
    # buying power (mana) comes only from the Robinhood connector; keep the last
    # connector value when a refresh (e.g. the watcher) doesn't supply one
    STATE.mkdir(exist_ok=True)
    with open(STATE / "account.lock", "w") as lock:      # the watcher, the live poller and the Fox all write here
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            prev = json.loads(ACCOUNT.read_text()) if ACCOUNT.exists() else {}
        except ValueError:                               # a damaged file: keep what can be read
            try:
                prev = json.JSONDecoder().raw_decode(ACCOUNT.read_text())[0]
            except ValueError:
                prev = {}
        for k in ("buying_power", "buying_power_futures", "buying_power_ts", "other_accounts", "buying_power_live",
                  "buying_power_live_ts", "pending_deposits"):
            if k in snapshot:
                snap[k] = snapshot[k]
            elif k in prev:
                snap[k] = prev[k]
        if "buying_power" in snapshot and "buying_power_ts" not in snapshot:
            snap["buying_power_ts"] = snap["ts"]
        write_atomic(ACCOUNT, json.dumps(snap, indent=2))
        prices_f = STATE / "prices.json"
        try:
            prices = json.loads(prices_f.read_text()) if prices_f.exists() else {}
        except ValueError:
            prices = {}
        prices.update({p["symbol"]: float(p["price"]) for p in pos})
        write_atomic(prices_f, json.dumps(prices, indent=2))
    return snap


PEAK_CONFIRM_S = 120                                   # a new high must hold this long before it becomes the peak


def update_peak(total: float, ts: str) -> float:
    """The peak HP (for damage / drawdown). A new high counts only once a LATER reading at least PEAK_CONFIRM_S
    after it is also above the old peak; the lower of the two becomes the peak. One glitched reading (a failed
    Robinhood response, a bad overnight print) can then never set a false peak."""
    try:
        rec = json.loads(PEAK.read_text())
    except (OSError, ValueError):
        rec = {}
    peak = float(rec.get("peak") or 0)
    if total <= peak:
        if rec.get("pending"):
            rec.pop("pending")
            write_atomic(PEAK, json.dumps(rec))
        return peak
    if not peak:                                       # the first reading ever
        write_atomic(PEAK, json.dumps({"peak": total, "ts": ts}))
        return total
    pend = rec.get("pending")
    try:
        age = (datetime.fromisoformat(ts) - datetime.fromisoformat(pend["ts"])).total_seconds() if pend else -1
    except (ValueError, KeyError, TypeError):
        age = -1
    if pend and age >= PEAK_CONFIRM_S:
        new = round(min(float(pend["value"]), total), 2)
        write_atomic(PEAK, json.dumps({"peak": new, "ts": ts, "confirmed_from": pend["ts"]}))
        return new
    if not pend or age < 0:
        rec["pending"] = {"value": total, "ts": ts}
    else:
        rec["pending"]["value"] = min(float(pend["value"]), total)
    write_atomic(PEAK, json.dumps(rec))
    return peak


def load_account(c: dict):
    if c.get("mode") != "live" or not ACCOUNT.exists():
        return None, None
    acct = json.loads(ACCOUNT.read_text())
    peak = update_peak(acct["total_value"], acct["ts"])
    pm_f = STATE / "peak_mana.json"
    pm = json.loads(pm_f.read_text())["peak"] if pm_f.exists() else 0.0
    bp = acct.get("buying_power")
    if bp is not None and float(bp) > pm:
        pm = float(bp)
        write_atomic(pm_f, json.dumps({"peak": pm, "ts": acct.get("buying_power_ts", acct["ts"])}))
    acct["peak_mana"] = pm or None
    return acct, peak


def level_up_if_ready(log=lambda m: None) -> dict | None:
    """The watcher's job (never the Fox's): when every promotion gate is met and level_ups.automatic is on,
    promote now, announce it in chat and by phone alert. Returns the new sheet, or None."""
    c = cfg()
    if not c.get("level_ups", {}).get("automatic"):
        return None
    acct, peak = load_account(c)
    sheet = compute(read_journal(), c, acct, peak)
    if not sheet["promotion_ready"]:
        return None
    nxt = sheet["approved_level"] + 1
    append("level_up", level=nxt, add_grounds={}, approved_by="user_setting",
           reason="automatic level-up by the watcher (level_ups.automatic, the user's setting): every gate met",
           checks=sheet["promotion_checks"])
    sheet = sync()["sheet"]
    msg = (f"⭐ The Fox reached Level {nxt}: {sheet['title']} (HP ${sheet['hp']:,.0f}). More slots and larger "
           f"position limits from now on. Next level at ${sheet['next_level_at']:,.0f}.")
    log(msg)
    try:
        from dreadfox import chat, notify
        chat.append("system", msg, note=True)
        notify.send("Level up", msg, "default", "star")
    except Exception:
        pass
    return sheet


def sync() -> dict:
    c = cfg()
    acct, peak = load_account(c)
    sheet = compute(read_journal(), c, acct, peak)
    lim = limits_for(sheet, c)
    STATE.mkdir(exist_ok=True)
    (STATE / "character_sheet.json").write_text(json.dumps(sheet, indent=2))
    (STATE / "limits.json").write_text(json.dumps(lim, indent=2))
    return {"sheet": sheet, "limits": lim}


def main(argv=None):
    p = argparse.ArgumentParser(prog="dreadfox.game")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("sheet")
    a = sub.add_parser("approve-level", help="USER ONLY: approve a promotion")
    a.add_argument("level", type=int)
    a.add_argument("--sector")
    a.add_argument("--tickers", default="")
    args = p.parse_args(argv)

    if args.cmd == "approve-level":
        if not sys.stdin.isatty():
            print("approve-level must be run by the user in an interactive terminal", file=sys.stderr)
            return 1
        sheet = compute(read_journal(), cfg())
        if args.level != sheet["approved_level"] + 1 or not sheet["promotion_ready"]:
            print(f"refused: current level {sheet['level']}, promotion_ready={sheet['promotion_ready']}",
                  file=sys.stderr)
            return 1
        add = {args.sector: [t.strip().upper() for t in args.tickers.split(",") if t.strip()]} \
            if args.sector else {}
        append("level_up", level=args.level, add_grounds=add, approved_by="user")
    out = sync()
    if args.cmd == "sheet":
        print(json.dumps(out, indent=2))
    else:
        print(status_line(out["sheet"], cfg()["start_hp"], color=sys.stdout.isatty()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
