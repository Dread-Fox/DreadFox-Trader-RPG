"""Packs: share your spells, skills and enchanted items with another install (an optional download).

The repo ships blank (dreadfox/defaults/): no tickers, skills, spells or items. A pack carries one install's
  - custom spells (config custom_spells),
  - skills (skills.json: active, off and proposed ones),
  - enchanted items that are crowned or ON (their recipes, backtests and champion marks),
  - the tickers those use (config assets + universe.csv rows) and the inverse pairs (pair_trading.pairs).
Never: account numbers, logins, alert topics (local.json), trades, the journal, memory, chat, standing orders, sessions.

Importing ADDS what is missing and never overwrites what the install already has. Everything arrives switched OFF
(the user's rule, 2026-12-11): spells disabled, skills off, items crowned but OFF and marked as switched off by the
user (so the Fox cannot switch them on: only the user does, in Inventory), tickers with trading off.

  python -m dreadfox.pack export [FILE]          write your pack (default ~/dreadfox-pack.json)
  python -m dreadfox.pack import FILE|URL         add a pack to this install (everything off)
  python -m dreadfox.pack show FILE|URL           what a pack holds, without importing
The owner's published pack: RELEASE_URL (a GitHub Release asset).
"""
import csv
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from dreadfox import game

FORMAT = "dreadfox-pack/1"
RELEASE_URL = "https://github.com/Dread-Fox/DreadFox-Trader-RPG/releases/latest/download/dreadfox-pack.json"
DEFAULT_OUT = Path.home() / "dreadfox-pack.json"
SKILL_STATUSES = ("active", "off", "proposed")
ITEM_STAGES = ("live", "deployed")
MAX_BYTES = 20 * 1024 * 1024


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _universe_rows() -> dict:
    from dreadfox import classify
    try:
        with classify.UNIVERSE.open(newline="") as f:
            return {r["Ticker"].upper(): r for r in csv.DictReader(f) if r.get("Ticker")}
    except OSError:
        return {}


# ---------------- export ----------------

def build() -> dict:
    """This install's pack (pure read)."""
    from dreadfox import gadgets, skills
    c = game.cfg()
    spells = c.get("custom_spells") or {}
    sk = [s for s in skills.load()["skills"] if s.get("status") in SKILL_STATUSES]
    lib = gadgets.load()
    assign = {k: a for k, a in lib["assign"].items() if a.get("stage") in ITEM_STAGES}
    gids = {a["gid"] for a in assign.values()}
    champs = {sym: ch for sym, ch in gadgets.champions().items() if ch.get("gid") in gids}
    pairs = (c.get("pair_trading") or {}).get("pairs") or []
    tickers = {a["symbol"] for a in assign.values()}
    for sp in spells.values():
        tickers |= {t.upper() for t in sp.get("tickers") or []}
    for s in sk:
        tickers |= {t.upper() for t in (s.get("scope") or {}).get("tickers") or []}
    for p in pairs:
        tickers |= {str(p.get("bull", "")).upper(), str(p.get("bear", "")).upper()} - {""}
    assets = {t: c["assets"][t] for t in sorted(tickers) if t in (c.get("assets") or {})}
    rows = _universe_rows()
    return {"format": FORMAT, "created": _now(),
            "custom_spells": spells, "skills": sk,
            "items": {"recipes": {g: lib["recipes"][g] for g in sorted(gids) if g in lib["recipes"]},
                      "assign": assign, "champions": champs},
            "assets": assets, "universe": [rows[t] for t in sorted(assets) if t in rows],
            "pairs": pairs}


def summary(p: dict) -> dict:
    a = p.get("items", {}).get("assign", {})
    return {"spells": [s.get("name") for s in p.get("custom_spells", {}).values()],
            "skills": [s.get("name") for s in p.get("skills", [])],
            "items": sorted(f"{x['symbol']}: {((p['items'].get('recipes') or {}).get(x['gid']) or {}).get('recipe', {}).get('title') or x['gid']}"
                            for x in a.values()),
            "tickers": sorted(p.get("assets", {})),
            "pairs": [f"{x.get('bull')}/{x.get('bear')}" for x in p.get("pairs", [])],
            "created": p.get("created")}


def export(path: str | Path | None = None) -> dict:
    p = build()
    out = Path(path).expanduser() if path else DEFAULT_OUT
    out.write_text(json.dumps(p, indent=1, ensure_ascii=False) + "\n")
    return {"path": str(out), **summary(p)}


# ---------------- import ----------------

def read(src: str) -> dict:
    """A pack from a file path or an http(s) URL. Raises ValueError when it isn't one."""
    src = str(src).strip()
    if src.startswith(("http://", "https://")):
        req = urllib.request.Request(src, headers={"User-Agent": "dreadfox-pack"})
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read(MAX_BYTES + 1)
    else:
        raw = Path(src).expanduser().read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError("that file is too big to be a pack")
    try:
        p = json.loads(raw)
    except ValueError:
        raise ValueError("that is not a DreadFox pack (not JSON)")
    if not isinstance(p, dict) or p.get("format") != FORMAT:
        raise ValueError(f"that is not a DreadFox pack (format {p.get('format') if isinstance(p, dict) else '?'})")
    return p


def apply(p: dict, source: str = "a pack") -> dict:
    """Add a pack's spells, skills, items and tickers that this install does not have yet, all switched OFF.
    Returns what was added and what was skipped (already here)."""
    from dreadfox import classify, control_panel as cp, gadgets, skills
    added = {"spells": [], "skills": [], "items": [], "tickers": [], "pairs": []}
    skipped = {"spells": [], "skills": [], "items": [], "tickers": []}
    why = f"imported from {source} ({_now()[:10]}): switched off until you switch it on"

    old = cp.load()
    new = json.loads(json.dumps(old))
    assets = new.setdefault("assets", {})
    for t, a in (p.get("assets") or {}).items():
        t = t.upper()
        if t in assets:
            skipped["tickers"].append(t)
            continue
        assets[t] = {**a, "enabled": False}            # the Fox may not trade it until you switch it on
        added["tickers"].append(t)
    spells = new.setdefault("custom_spells", {})
    for sid, sp in (p.get("custom_spells") or {}).items():
        if sid in spells:
            skipped["spells"].append(sp.get("name", sid))
            continue
        spells[sid] = {**sp, "enabled": False, "imported": why}
        added["spells"].append(sp.get("name", sid))
    pt = new.setdefault("pair_trading", {})
    have = {(x.get("bull"), x.get("bear")) for x in pt.get("pairs") or []}
    for x in p.get("pairs") or []:
        if (x.get("bull"), x.get("bear")) not in have:
            pt.setdefault("pairs", []).append(x)
            added["pairs"].append(f"{x.get('bull')}/{x.get('bear')}")
    if new != old:
        cp.save(new, old, reason=f"pack import from {source}")

    rows = _universe_rows()
    new_rows = [r for r in p.get("universe") or [] if r.get("Ticker", "").upper() in added["tickers"]
                and r["Ticker"].upper() not in rows]
    if new_rows:
        if not classify.UNIVERSE.exists() and (game.DEFAULTS / "universe.csv").exists():
            classify.UNIVERSE.write_text((game.DEFAULTS / "universe.csv").read_text())
        fields = ["Sector", "Ticker", "Company_or_Fund", "Group", "Status"]
        with classify.UNIVERSE.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            for r in new_rows:
                w.writerow({**r, "Status": f"Imported from {source}"})

    d = skills.load()
    ids = {s["id"] for s in d["skills"]}
    for s in p.get("skills") or []:
        if s.get("id") in ids:
            skipped["skills"].append(s.get("name"))
            continue
        d["skills"].append({**s, "status": "off", "imported": why})
        added["skills"].append(s.get("name"))
    if added["skills"]:
        skills.save(d)

    lib = gadgets.load()
    items = p.get("items") or {}
    for g, r in (items.get("recipes") or {}).items():
        lib["recipes"].setdefault(g, r)
    for k, a in (items.get("assign") or {}).items():
        if k in lib["assign"]:
            skipped["items"].append(k)
            continue
        a = {kk: v for kk, v in a.items() if kk not in ("deployed", "recalled")}
        a.update(stage="live", since=_now(), user_off={"at": _now(), "why": why}, imported=source)
        lib["assign"][k] = a
        added["items"].append(f"{a['symbol']}: {gadgets.title(a['gid'], lib)}")
    if added["items"]:
        gadgets.save(lib)
        champs = gadgets.champions()
        for sym, ch in (items.get("champions") or {}).items():
            if sym not in champs and gadgets.key(ch.get("gid", ""), sym) in lib["assign"]:
                champs[sym] = ch
        gadgets._save_champs(champs)
    game.append("pack_imported", source=source, **{k: len(v) for k, v in added.items()})
    return {"added": added, "skipped": skipped}


def import_(src: str) -> dict:
    return apply(read(src), source=src if len(src) < 200 else "a pack")


def main(argv):
    if not argv or argv[0] not in ("export", "import", "show"):
        print(__doc__)
        return 1
    if argv[0] == "export":
        print(json.dumps(export(argv[1] if len(argv) > 1 else None), indent=2, ensure_ascii=False))
    elif argv[0] == "show":
        print(json.dumps(summary(read(argv[1] if len(argv) > 1 else RELEASE_URL)), indent=2, ensure_ascii=False))
    else:
        print(json.dumps(import_(argv[1] if len(argv) > 1 else RELEASE_URL), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
