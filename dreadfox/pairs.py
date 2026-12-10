"""Inverse-pair trading and dynamic sizing (the user's design, 2026-12-09).

Pairs: a leveraged bull ETF and its inverse on the same underlying (TQQQ/SQQQ, AGQ/ZSL, NUGT/DUST, UGL/GLL,
UCO/SCO; config pair_trading.pairs). A pair is ACTIVE when an enchanted item is switched on for both of its tickers.
- Budget: the exposure ceiling (exposure.max_total_invested_pct of account value) is split evenly across the active
  pairs; other buys (dip buys, other items) share the same ceiling and take what they need first.
- Split: the Fox decides each pair's bull/bear split (`pairs split`), journaled with his reason. Until he does, a
  pair whose underlying tends to appreciate over time (lean "bull": tech, gold, silver, miners) starts at
  default_bull_pct.bull (60/40); others at 50/50. Holding the bull side at a loss is statistically better than the
  inverse on such assets, so he favours it unless the evidence clearly argues otherwise.
- Item buys on a pair ticker are sized from that ticker's share of its pair's budget; every other item buy from
  gadgets.live.pct_of_hp. Either way the size is scaled by the item's evidence (conviction, below).
- The Fox's own buys scale with the probability he gives the trade (`pairs size SYM PROB`).

Conviction (0..1) of an item on a ticker, from its latest backtest there (the Warden's retest): the mean of win rate
above 50%, sample size, out-of-sample return (trusted by how many out-of-sample trades back it) and worst drawdown.
It maps linearly onto pair_trading.conviction_mult [min, max] (default 0.5x..2x: at most 4x between the weakest and
the strongest evidence).

  .venv/bin/python -m dreadfox.pairs status                     pairs, splits, budgets and room
  .venv/bin/python -m dreadfox.pairs split BULL_SYM PCT "why"   the bull side's % of its pair's budget (0..100)
  .venv/bin/python -m dreadfox.pairs size SYM PROB              dollars for a buy you give PROB % to work (0..100)
"""
import json
import sys
from datetime import datetime, timezone

from dreadfox import game

SPLITS = game.STATE / "pair_splits.json"
DEFAULTS = {"enabled": True, "default_bull_pct": {"bull": 60.0, "neutral": 50.0}, "conviction_mult": [0.5, 2.0],
            "fox_prob_mult": [0.5, 2.0], "pairs": []}


def cfg(c: dict | None = None) -> dict:
    return {**DEFAULTS, **(c or game.cfg()).get("pair_trading", {})}


def pairs(c: dict | None = None) -> list:
    return [p for p in cfg(c)["pairs"] if p.get("bull") and p.get("bear")]


def _on_tickers() -> set:
    from dreadfox import gadgets
    return {a["symbol"].upper() for a in gadgets.deployed()}


def active(c: dict | None = None, on: set | None = None) -> list:
    """Pairs with an enchanted item switched on for both tickers."""
    if not cfg(c)["enabled"]:
        return []
    on = _on_tickers() if on is None else on
    return [p for p in pairs(c) if p["bull"].upper() in on and p["bear"].upper() in on]


def _splits() -> dict:
    try:
        return json.loads(SPLITS.read_text())
    except (OSError, ValueError):
        return {}


def split(p: dict, c: dict | None = None) -> dict:
    """{"bull_pct", "why", "by", "ts"} for a pair: the Fox's latest split, else the default for its lean."""
    s = _splits().get(p["bull"].upper())
    if s:
        return s
    d = cfg(c)["default_bull_pct"]
    pct = d.get("bull", 60.0) if p.get("lean") == "bull" else d.get("neutral", 50.0)
    return {"bull_pct": float(pct), "why": f"default for a {p.get('lean', 'neutral')}-leaning pair", "by": "default"}


def set_split(bull: str, pct: float, why: str, by: str = "fox") -> dict:
    bull = bull.upper()
    p = next((x for x in pairs() if x["bull"].upper() == bull), None)
    if not p:
        raise ValueError(f"{bull} is not the bull side of a configured pair "
                         f"({', '.join(x['bull'] + '/' + x['bear'] for x in pairs())})")
    pct = float(pct)
    if not 0 <= pct <= 100:
        raise ValueError("the bull side's share must be 0..100 %")
    if not why.strip():
        raise ValueError("give a reason")
    d = _splits()
    old = d.get(bull, {}).get("bull_pct")
    d[bull] = {"bull_pct": pct, "why": why, "by": by, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    game.STATE.mkdir(exist_ok=True)
    SPLITS.write_text(json.dumps(d, indent=1))
    game.append("pair_split", bull=bull, bear=p["bear"].upper(), bull_pct=pct, old=old, why=why, by=by)
    return {"pair": f"{bull}/{p['bear'].upper()}", **d[bull]}


def _account() -> dict:
    return json.loads(game.ACCOUNT.read_text())


def ceiling(acct: dict | None = None, c: dict | None = None) -> float:
    acct = acct or _account()
    total = float(acct["cash"]) + sum(float(p["qty"]) * float(p["price"]) for p in acct["positions"])
    return total * (c or game.cfg()).get("exposure", {}).get("max_total_invested_pct", 100.0) / 100


def allocation(sym: str, acct: dict | None = None, c: dict | None = None, on: set | None = None) -> dict | None:
    """A ticker's share of its active pair's budget: {"pair", "side", "share_pct", "dollars", "held", "room"};
    None when the ticker is not in an active pair."""
    c = c or game.cfg()
    sym = sym.upper()
    act = active(c, on)
    p = next((x for x in act if sym in (x["bull"].upper(), x["bear"].upper())), None)
    if not p:
        return None
    acct = acct or _account()
    per_pair = ceiling(acct, c) / len(act)
    bull_pct = split(p, c)["bull_pct"]
    side = "bull" if sym == p["bull"].upper() else "bear"
    share = bull_pct if side == "bull" else 100 - bull_pct
    dollars = per_pair * share / 100
    held = sum(float(x["qty"]) * float(x["price"]) for x in acct["positions"] if x["symbol"].upper() == sym)
    return {"pair": f"{p['bull'].upper()}/{p['bear'].upper()}", "side": side, "share_pct": share,
            "dollars": round(dollars, 2), "held": round(held, 2), "room": round(dollars - held, 2)}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def conviction(gid: str, sym: str) -> tuple:
    """(0..1, words) from the item's latest retest on this ticker; 0.5 when there is none yet."""
    from dreadfox import gadgets
    try:
        row = json.loads(gadgets.RETEST.read_text())["rows"].get(f"{gid}|{sym.upper()}")
    except (OSError, ValueError, KeyError, AttributeError):
        row = None
    if not row or not row.get("trades"):
        return 0.5, "no backtest on this ticker yet: middle conviction"
    n, win = float(row["trades"]), float(row.get("win") or 0)
    oos, on = float(row.get("oos") or 0), float(row.get("oos_trades") or 0)
    dd = float(row.get("dd") or 0)
    s_win = _clamp((win - 50) / 50)
    s_n = n / (n + 10)
    s_oos = 0.5 + (_clamp(0.5 + oos / 20) - 0.5) * on / (on + 3)
    s_dd = 1 / (1 + dd / 25)
    score = (s_win + s_n + s_oos + s_dd) / 4
    return score, (f"conviction {score:.2f} (win {win:.0f}% over {n:.0f} trades, out-of-sample {oos:+.1f}% over "
                   f"{on:.0f}, worst drop {dd:.1f}%)")


def _mult(score: float, rng: list) -> float:
    lo, hi = float(rng[0]), float(rng[1])
    return lo + (hi - lo) * _clamp(score)


def item_dollars(gid: str, sym: str, layers: int = 1, hp: float | None = None, c: dict | None = None,
                 acct: dict | None = None, weight_mult: float = 1.0) -> tuple:
    """What an item's buy (one layer) should spend: (dollars, words). On a pair ticker: the ticker's pair allocation
    per layer x conviction scaled so the strongest evidence spends all of it (min/max of the multiplier range), never
    more than the room left; elsewhere gadgets.live.pct_of_hp of HP x the War Council weight x conviction."""
    c = c or game.cfg()
    pc = cfg(c)
    score, why = conviction(gid, sym)
    L = max(1, int(layers or 1))
    a = allocation(sym, acct, c)
    if a:
        lo, hi = (float(x) for x in pc["conviction_mult"])
        frac = _mult(score, pc["conviction_mult"]) / hi            # strongest evidence: the full allocation
        want = max(0.0, min(a["dollars"] / L * frac, a["room"]))
        return want, (f"{a['pair']} {a['side']} side {a['share_pct']:.0f}% of its pair budget "
                      f"(${a['dollars']:,.0f}, ${max(a['room'], 0):,.0f} left), x{frac:.2f} for {why}")
    from dreadfox import gadgets
    hp = hp if hp is not None else game.sync()["sheet"]["hp"]
    m = _mult(score, pc["conviction_mult"])
    want = hp * gadgets.cfg()["pct_of_hp"] / 100 * weight_mult * m / L
    return want, f"x{m:.2f} for {why}"


def fox_dollars(sym: str, prob: float, c: dict | None = None, acct: dict | None = None) -> dict:
    """The Fox's buy size for a trade he gives `prob` % to work: 50 % or less -> the bottom of fox_prob_mult, 90 %
    or more -> the top, linear between. On a pair ticker it is a share of the ticker's pair room; elsewhere of
    sizing.position_pct_of_hp of HP. Always within the exposure ceiling's room."""
    c = c or game.cfg()
    pc = cfg(c)
    lo, hi = (float(x) for x in pc["fox_prob_mult"])
    m = _mult((float(prob) - 50) / 40, pc["fox_prob_mult"])
    acct = acct or _account()
    invested = sum(float(p["qty"]) * float(p["price"]) for p in acct["positions"])
    cap_room = max(0.0, ceiling(acct, c) - invested)
    a = allocation(sym, acct, c)
    if a:
        want = max(0.0, a["room"]) * m / hi
        basis = f"{a['pair']} {a['side']} side: ${max(a['room'], 0):,.0f} of its ${a['dollars']:,.0f} share left"
    else:
        hp = game.sync()["sheet"]["hp"]
        want = hp * c["sizing"]["position_pct_of_hp"] / 100 * m
        basis = f"{c['sizing']['position_pct_of_hp']:g}% of HP (${hp:,.0f})"
    dollars = min(want, cap_room)
    return {"symbol": sym.upper(), "prob": float(prob), "mult": round(m, 2), "dollars": round(dollars, 2),
            "basis": basis, "exposure_room": round(cap_room, 2)}


def md() -> str:
    c = game.cfg()
    pc = cfg(c)
    if not pc["enabled"]:
        return "## Inverse pairs\n- Pair trading is off (pair_trading.enabled)."
    try:
        acct = _account()
        on = _on_tickers()
    except Exception as e:
        return f"## Inverse pairs\n- (could not read the account or items: {e})"
    act = active(c, on)
    lines = ["## Inverse pairs (your budget split; `pairs split BULL PCT \"why\"` changes it)",
             f"- Exposure ceiling ${ceiling(acct, c):,.0f}; active pairs (both items on): {len(act)}"
             + (f", ${ceiling(acct, c) / len(act):,.0f} each" if act else "")]
    for p in pairs(c):
        s = split(p, c)
        tag = "ACTIVE" if p in act else "inactive (an item is off on " + ", ".join(
            t for t in (p["bull"], p["bear"]) if t.upper() not in on) + ")"
        line = f"- **{p['bull']}/{p['bear']}** ({p.get('lean', 'neutral')}-leaning) {tag}: bull {s['bull_pct']:g}% ({s['by']}: {s['why']})"
        if p in act:
            for t in (p["bull"], p["bear"]):
                a = allocation(t, acct, c, on)
                line += f"; {t} ${a['dollars']:,.0f} (held ${a['held']:,.0f}, room ${a['room']:,.0f})"
        lines.append(line)
    lines.append("- Favour the bull side of bull-leaning pairs (tech, gold, silver, miners: they appreciate over time, "
                 "so a bull position held at a loss recovers more often than the inverse). Go under 50% bull only on "
                 "clear evidence, and say what it is. Size your own buys with `pairs size SYM PROB`.")
    return "\n".join(lines)


def main(argv):
    if not argv or argv[0] == "status":
        print(md())
    elif argv[0] == "split" and len(argv) >= 4:
        import os
        by = "fox" if os.environ.get("DREADFOX_WORKSHOP_SOURCE") == "fox" else "user"
        print(json.dumps(set_split(argv[1], float(argv[2]), " ".join(argv[3:]), by)))
    elif argv[0] == "size" and len(argv) == 3:
        print(json.dumps(fox_dollars(argv[1], float(argv[2]))))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
