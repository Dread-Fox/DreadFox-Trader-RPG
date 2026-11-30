"""Auto-classify tickers: game sector, element and item type, from Robinhood's own data.

Robinhood's fundamentals give every ticker a `sector` + `industry` (a broad economic
classification: GD is "Electronic Technology / Aerospace & Defense") and a one-line
`description`. Every ETF comes back as "Miscellaneous / Investment Trusts Or Mutual
Funds", so funds are classified from their description instead ("3x", "inverse",
"silver", "dividend", ...).

Priority:  1. the user's universe.csv row (always wins)
           2. stocks: Robinhood industry -> game sector
           3. funds: description keywords
           4. otherwise "Unclassified" and flagged for the user (never guessed)

  python -m dreadfox.classify MU NVDA SPCX      show the classification
  python -m dreadfox.classify --add MU NVDA     add unknown tickers to the universe (marked auto)
"""
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from dreadfox import game

HERE = Path(__file__).resolve().parent
UNIVERSE = HERE / "universe.csv"
CACHE = game.STATE / "classify_cache.json"

# Robinhood industry -> game sector (stocks). Checked in order; first substring match wins.
INDUSTRY_MAP = [
    ("aerospace & defense", "Defense"),
    ("semiconductor", "Technology"), ("computer", "Technology"), ("software", "Technology"),
    ("electronic", "Technology"), ("internet", "Technology"), ("data processing", "Technology"),
    ("information technology", "Technology"), ("telecommunications equipment", "Technology"),
    ("specialty telecommunications", "Communications"), ("wireless", "Communications"),
    ("major telecommunications", "Communications"), ("broadcasting", "Communications"),
    ("cable", "Communications"), ("publishing", "Communications"), ("movies", "Communications"),
    ("precious metals", "Gold & Silver Miners"), ("steel", "Metals - Industrial"), ("aluminum", "Metals - Industrial"),
    ("other metals", "Metals - Industrial"),
    ("oil", "Energy - Oil"), ("gas pipelines", "Energy - Oil"), ("integrated oil", "Energy - Oil"),
    ("coal", "Energy - Oil"), ("alternative power", "Utilities"), ("electric utilities", "Utilities"),
    ("water utilities", "Utilities"), ("gas distributors", "Utilities"),
    ("pharmaceutical", "Healthcare"), ("biotech", "Healthcare"), ("medical", "Healthcare"),
    ("hospital", "Healthcare"), ("health", "Healthcare"),
    ("bank", "Financials"), ("insurance", "Financials"), ("investment manager", "Financials"),
    ("finance", "Financials"), ("investment bank", "Financials"), ("brokers", "Financials"),
    ("real estate", "Real Estate"),
    ("retail", "Consumer"), ("restaurant", "Consumer"), ("apparel", "Consumer"), ("food", "Consumer"),
    ("beverage", "Consumer"), ("household", "Consumer"), ("motor vehicles", "Consumer"),
    ("hotels", "Consumer"), ("recreational", "Consumer"), ("tobacco", "Consumer"),
    ("industrial", "Industrials"), ("trucking", "Industrials"), ("railroads", "Industrials"),
    ("airlines", "Industrials"), ("construction", "Industrials"), ("machinery", "Industrials"),
    ("chemicals", "Materials"), ("forest", "Materials"), ("agricultural", "Materials"),
]

# Fund description keywords -> game sector (first match wins; order matters).
FUND_MAP = [
    (r"miners|mining", "Gold & Silver Miners"),           # NUGT/DUST track miner indexes, not the metal
    (r"\bsilver\b", "Metals - Silver"), (r"\bgold\b", "Metals - Gold"),
    (r"crude|\boil\b", "Energy - Oil"), (r"natural gas", "Energy - Oil"),
    (r"bitcoin|ether|crypto", "Cryptocurrency"),
    (r"uranium|nuclear", "Nuclear"),
    (r"treasur|\bbond|aggregate|fixed income|municipal", "Bonds"),
    (r"semiconductor|nasdaq|technology|\btech\b", "Technology"),
    (r"defen[cs]e|aerospace", "Defense"),
    (r"health|biotech|pharma", "Healthcare"),
    (r"financial|bank", "Financials"),
    (r"real estate|reit", "Real Estate"),
    (r"utilit", "Utilities"),
    (r"dividend|income|premium|covered call|option", "Income"),
    (r"s&p 500|total (stock )?market|large-cap|broad", "Broad Market"),
]

LEVERAGED = re.compile(r"\b[2-3](\.\d)?x\b|\bultra(pro)?\b|leveraged", re.I)
INVERSE = re.compile(r"inverse|\(-\s*[1-3]x\)|-\s*[1-3]x\b|ultrashort|\bshort\b|\bbear\b", re.I)
INCOME_FUND = re.compile(r"dividend|income|premium|covered call|yield|distribution", re.I)
BOND_FUND = re.compile(r"treasur|\bbond|fixed income|aggregate|municipal", re.I)


def _cfg_item_types(c: dict) -> dict:
    return c.get("item_types", {})


def item_type(kind: str, leveraged: bool, inverse: bool, dividend_yield: float, text: str, c: dict) -> str:
    """kind: 'stock' or 'fund'. Returns an item type key from config.item_types."""
    if inverse:
        return "hedge"
    if leveraged:
        return "leveraged"
    if kind == "fund":
        if BOND_FUND.search(text):
            return "bond_etf"
        if INCOME_FUND.search(text):
            return "income_etf"
        return "fund"
    min_yield = c.get("classify", {}).get("dividend_stock_min_yield_pct", 2.5)
    return "dividend_stock" if dividend_yield >= min_yield else "stock"


def classify(sym: str, f: dict, c: dict, user_sector: str | None = None) -> dict:
    """Pure: Robinhood fundamentals dict -> classification."""
    industry = (f.get("industry") or "").strip()
    rh_sector = (f.get("sector") or "").strip()
    desc = (f.get("description") or "").strip()
    is_fund = rh_sector.lower() == "miscellaneous" and "trust" in industry.lower() or "mutual fund" in industry.lower()
    kind = "fund" if is_fund else "stock"
    first = desc.split(".")[0] if desc else ""
    lev = bool(is_fund and LEVERAGED.search(first))
    inv = bool(is_fund and INVERSE.search(first))
    try:
        dy = float(f.get("dividend_yield") or 0)
    except ValueError:
        dy = 0.0
    sector, source, confident = None, None, False
    if user_sector:
        sector, source, confident = user_sector, "universe.csv", True
    elif kind == "stock" and re.search(r"uranium|nuclear fuel", desc, re.I):
        sector, source, confident = "Nuclear", "company description: uranium / nuclear fuel", True
    elif kind == "fund" and BOND_FUND.search(first):
        sector, source, confident = "Bonds", f"fund description: {first[:80]}", True
    elif kind == "fund" and not (lev or inv) and INCOME_FUND.search(desc):
        sector, source, confident = "Income", f"income fund: {first[:80]}", True
    elif kind == "stock":
        low = industry.lower()
        for key, sec in INDUSTRY_MAP:
            if key in low:
                sector, source, confident = sec, f"Robinhood industry: {industry}", True
                break
    else:
        for pat, sec in FUND_MAP:
            if re.search(pat, first, re.I):
                sector, source, confident = sec, f"fund description: {first[:80]}", True
                break
    if not sector:
        sector, source = "Unclassified", f"Robinhood: {rh_sector} / {industry}"
    it = item_type(kind, lev, inv, dy, desc, c)
    el = element_for(sector, c)
    return {"symbol": sym.upper(), "sector": sector, "element": el["name"], "element_icon": el["icon"],
            "item_type": it, "slot": _cfg_item_types(c).get(it, {}).get("slot", "backpack"),
            "kind": kind, "leveraged": lev, "inverse": inv, "dividend": dy > 0,
            "dividend_yield": round(dy, 2), "confident": confident, "source": source,
            "rh_sector": rh_sector, "rh_industry": industry}


def element_for(sector: str, c: dict) -> dict:
    els = c.get("elements", {})
    if sector in els:
        return els[sector]
    base = sector.split(" - ")[0]                 # "Metals - Copper" -> "Metals"
    return els.get(base, els.get("Unclassified", {"name": "Mundane", "icon": "·", "color": "#a08f9f"}))


# ---------------- universe + cache ----------------

def universe_rows() -> list:
    with UNIVERSE.open(newline="") as f:
        return list(csv.DictReader(f))


def user_sector(sym: str) -> str | None:
    for r in universe_rows():
        if r["Ticker"].strip().upper() == sym.upper():
            return r["Sector"].strip()
    return None


def _cache() -> dict:
    return json.loads(CACHE.read_text()) if CACHE.exists() else {}


def lookup(symbols: list, rh=None, refresh: bool = False) -> dict:
    """Classify symbols using Robinhood fundamentals (robin_stocks), cached per symbol."""
    c = game.cfg()
    cache = _cache()
    need = [s.upper() for s in symbols if refresh or s.upper() not in cache]
    if need:
        if rh is None:
            import rh_individual.broker as broker
            broker.login()
            rh = broker.rh
        for i in range(0, len(need), 20):
            for f in rh.get_fundamentals(need[i:i + 20]) or []:
                if f and f.get("symbol"):
                    cache[f["symbol"].upper()] = {"f": {k: f.get(k) for k in
                                                        ("sector", "industry", "description", "dividend_yield")},
                                                  "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        game.STATE.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(cache, indent=2))
    out = {}
    for s in symbols:
        s = s.upper()
        f = cache.get(s, {}).get("f")
        out[s] = classify(s, f, c, user_sector(s)) if f else \
            {"symbol": s, "sector": user_sector(s) or "Unclassified", "confident": False, "source": "no data"}
    return out


def add_to_universe(symbols: list, rh=None) -> list:
    """Add tickers that aren't in the universe yet (auto-classified, marked 'Auto') and to
    config.assets. Returns the rows added; unconfident ones are flagged for the user."""
    known = {r["Ticker"].strip().upper() for r in universe_rows()}
    new = [s.upper() for s in symbols if s.upper() not in known]
    if not new:
        return []
    cls = lookup(new, rh)
    added = []
    with UNIVERSE.open("a", newline="") as f:
        w = csv.writer(f)
        for s in new:
            k = cls[s]
            status = "Auto" if k.get("confident") else "Auto - NEEDS REVIEW"
            w.writerow([k["sector"], s, "", k.get("item_type", ""), status])
            added.append(k)
    cfg_path = game.CONFIG
    c = json.loads(cfg_path.read_text())
    for k in added:
        c["assets"].setdefault(k["symbol"], {
            "sectors": [k["sector"]], "leveraged": bool(k.get("leveraged")), "inverse": bool(k.get("inverse")),
            "item_type": k.get("item_type", "stock"), "trades_24h": None,
            "dividend": bool(k.get("dividend")), "enabled": bool(k.get("confident")), "auto": True})
    cfg_path.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    return added


def main(argv):
    add = "--add" in argv
    syms = [a for a in argv if not a.startswith("--")]
    if not syms:
        print(__doc__)
        return 1
    if add:
        for k in add_to_universe(syms):
            print(f"added {k['symbol']}: {k['sector']} ({k.get('item_type')})"
                  + ("" if k.get("confident") else "  ⚠ needs your review (disabled until confirmed)"))
    for s, k in lookup(syms).items():
        print(f"{s:6} {k['sector']:18} {k.get('element_icon', '')} {k.get('element', ''):10} "
              f"{k.get('item_type', '?'):15} {k.get('slot', ''):10} ← {k.get('source')}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
