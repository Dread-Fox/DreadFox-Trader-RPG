"""Enchanted items: what kind of item a strategy becomes, decided by the asset type of its ticker.

The owl names each enchanted item from what the ticker is and what the strategy does; its KIND is not his
choice, it follows the asset (a single stock is an Item, a leveraged ETF a Spell, an inverse ETF a Hex, ...).

  .venv/bin/python -m dreadfox.kinds [SYM ...]      show each ticker's identity and kind
"""
import json
import sys

from dreadfox import game, skin

NAMES = game.STATE / "ticker_names.json"

# kind: (label, icon, what it stands for, naming hint for the owl)
KINDS = {
    "item": ("Item", "⚔", "a common stock", "a weapon or tool: blade, axe, lance, hammer, bow"),
    "charm": ("Charm", "📿", "a dividend stock", "an amulet, talisman or pendant"),
    "spell": ("Spell", "✨", "a leveraged bull ETF", "offensive magic, amplified force: bolt, surge, flare"),
    "hex": ("Hex", "🌑", "an inverse / bear ETF", "a dark spell that profits from a fall: curse, blight, hex"),
    "chaos_rune": ("Chaos rune", "🌀", "a volatility ETF/ETN", "storm and chaos magic"),
    "enchanted_weapon": ("Enchanted weapon", "🗡", "a single-stock leveraged ETF",
                         "an item with a spell bound in: the company's weapon, empowered"),
    "banner": ("Banner", "🚩", "a broad index ETF", "a standard or banner of the realm"),
    "sigil": ("Sigil", "🔰", "a sector ETF", "a guild seal or crest"),
    "elixir": ("Elixir", "⚱", "a commodity ETF (metals, energy, agriculture)", "an alchemical elixir, tincture or draught"),
    "ward": ("Ward", "🛡", "a bond ETF", "a protective ward, aegis or bulwark"),
    "chalice": ("Chalice", "🏆", "an income / covered-call ETF", "a chalice, grail or tithe-bowl that pays out"),
    "arcane_rune": ("Arcane rune", "🔮", "a crypto ETF", "an arcane rune or glyph"),
    "deed": ("Deed", "🏰", "a REIT", "a deed, keep or charter of land"),
    "foreign_relic": ("Foreign relic", "🗿", "an ADR (a foreign company)", "a relic from a far land"),
    "scroll": ("Scroll", "📜", "an option (call/put)", "a single-use scroll that burns out at expiry"),
    "runestone": ("Runestone", "🪨", "a crypto coin (24/7)", "a runestone that never sleeps"),
    "prophecy": ("Prophecy", "🔭", "a futures contract", "a prophecy of a future price"),
    "omen": ("Omen", "👁", "an event contract", "an omen"),
}
# the Fox trades stocks and ETFs today; these kinds are named for later
NOT_TRADED_YET = {"scroll", "runestone", "prophecy", "omen"}

_CRYPTO = ("bitcoin", "ether", "ethereum", "crypto", "solana", "blockchain")
_VOL = ("vix", "volatility index", "volatility futures", "short-term futures index")
_COMMODITY = ("gold", "silver", "oil", "crude", "natural gas", "copper", "platinum", "palladium", "commodit",
              "agricultur", "wheat", "corn", "uranium")
_BOND = ("treasury", "bond", "t-bill", "aggregate", "fixed income")
_INDEX = ("s&p 500", "qqq", "nasdaq-100", "nasdaq 100", "russell", "total market", "total stock", "dow jones",
          "msci", "all-world", "world index")
_SECTOR = ("sector", "select sector", "semiconductor", "technology", "financial", "energy", "health care",
           "healthcare", "industrial", "utilities", "materials", "real estate", "biotech", "miners", "defense",
           "aerospace")


def names() -> dict:
    try:
        return json.loads(NAMES.read_text())
    except (OSError, ValueError):
        return {}


def refresh_names(symbols: list) -> dict:
    """Fetch the official names/types of tickers from Robinhood (read-only) into the cache."""
    import rh_individual.broker as broker
    broker.login()
    out = names()
    for i in range(0, len(symbols), 20):
        for x in broker.rh.get_instruments_by_symbols(symbols[i:i + 20]) or []:
            if x:
                out[x["symbol"]] = {"name": x.get("simple_name") or x.get("name"), "full": x.get("name"),
                                    "type": x.get("type"), "country": x.get("country")}
    NAMES.write_text(json.dumps(out, indent=1))
    return out


def _description(sym: str) -> str:
    try:
        cache = json.loads((game.STATE / "classify_cache.json").read_text())
        return ((cache.get(sym) or {}).get("f") or {}).get("description") or ""
    except (OSError, ValueError):
        return ""


def kind_for(sym: str, c: dict | None = None) -> str:
    """The enchanted-item kind of a ticker, from its asset type."""
    c = c or game.cfg()
    sym = sym.upper()
    a = c.get("assets", {}).get(sym) or {}
    nm = names().get(sym) or {}
    text = " ".join([str(nm.get("full") or ""), str(a.get("group") or ""), _description(sym)]).lower()
    rtype = (nm.get("type") or "").lower()
    it = a.get("item_type")
    lev, inv = bool(a.get("leveraged")), bool(a.get("inverse")) or it == "hedge"
    is_fund = rtype in ("etp", "etf", "etn") or it in ("fund", "leveraged", "hedge", "income_etf", "bond_etf")
    if rtype == "adr":
        return "foreign_relic"
    if rtype == "reit" or "real estate investment trust" in text or " reit" in f" {text}":
        return "deed" if not is_fund else "sigil"
    if not is_fund:
        return "charm" if it == "dividend_stock" else "item"
    if any(k in text for k in _VOL):
        return "chaos_rune"
    if inv:
        return "hex"
    if lev and nm.get("full") and not any(k in text for k in _INDEX + _COMMODITY + _CRYPTO + ("sector", "miners")) \
            and any(k in text for k in ("shares", "daily target", "2x", "1.5x")):
        return "enchanted_weapon"            # e.g. a 2x single-stock ETF
    if any(k in text for k in _CRYPTO):
        return "arcane_rune"
    if lev:
        return "spell"
    if it == "bond_etf" or any(k in text for k in _BOND):
        return "ward"
    if it == "income_etf" or any(k in text for k in ("premium income", "covered call", "income etf", "dividend")):
        return "chalice"
    if any(k in text for k in _COMMODITY) and not any(k in text for k in ("miners", "mining")):
        return "elixir"
    if any(k in text for k in _INDEX):
        return "banner"
    if any(k in text for k in _SECTOR) or it == "fund":
        return "sigil"
    return "banner"


def table() -> dict:
    """KINDS as the active skin names them (keys never change)."""
    return skin.kinds(KINDS)


def label(kind: str) -> str:
    k = table().get(kind)
    return f"{k[1]} {k[0]}" if k else kind


def identity(sym: str, c: dict | None = None) -> str:
    """What the ticker is, in one line, for the owl's naming."""
    c = c or game.cfg()
    sym = sym.upper()
    a = c.get("assets", {}).get(sym) or {}
    nm = names().get(sym) or {}
    k = kind_for(sym, c)
    flags = [f for f, on in (("leveraged", a.get("leveraged")), ("inverse", a.get("inverse")),
                             ("pays dividends", a.get("dividend"))) if on]
    d = _description(sym)
    return (f"{sym} = {nm.get('full') or nm.get('name') or sym}"
            + (f" ({nm['country']})" if nm.get("country") and nm["country"] != "US" else "")
            + f"; {', '.join((a.get('sectors') or []) + ([a['group']] if a.get('group') else []))}"
            + (f"; {', '.join(flags)}" if flags else "")
            + f"; enchanted kind: {table()[k][0]} ({table()[k][2]}; name it as {table()[k][3]})"
            + (f". {d[:220]}" if d else ""))


def main(argv):
    c = game.cfg()
    syms = [s.upper() for s in argv] or sorted(c.get("assets", {}))
    for s in syms:
        print(identity(s, c))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


def icon(kind: str | None, default: str = "·") -> str:
    k = table().get(kind or "")
    return k[1] if k else default


def name_of(kind: str | None) -> str:
    k = table().get(kind or "")
    return k[0] if k else skin.t(kind or "enchanted item")
