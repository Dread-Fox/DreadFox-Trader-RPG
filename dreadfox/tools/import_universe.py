"""Import the user's ticker-universe workbook into universe.csv + config.assets.

  .venv/bin/python -m dreadfox.tools.import_universe PATH.xlsx [--extra MU,NVDA,SPCX] [--dry-run]

The workbook's "Ticker Universe" sheet has: Sector / Category | Ticker | Notes.
Its categories become scanner GROUP labels; each ticker's War Council SECTOR is the market it
moves with (leveraged/inverse ETFs join their underlying). Item types come from the
auto-classifier (Robinhood data); existing per-ticker settings in config.assets are kept.
"""
import argparse
import csv
import json
import sys

from dreadfox import classify, game

# workbook category -> market sector (per ticker overrides below)
GROUP_SECTOR = {
    "Nuclear": "Nuclear",
    "Defense": "Defense",
    "Gold & Silver Miners": "Gold & Silver Miners",
    "Agriculture": "Agriculture",
    "Oil Leverage": "Energy - Oil",
    "Technology / Index Leverage": "Technology",
    "Bitcoin Leverage": "Cryptocurrency",
    "Income ETFs": "Income",
}
TICKER_SECTOR = {                                  # "Metals & Commodity Leverage" splits by underlying
    "SLV": "Metals - Silver", "AGQ": "Metals - Silver", "ZSL": "Metals - Silver",
    "UGL": "Metals - Gold", "GLL": "Metals - Gold",
    "NUGT": "Gold & Silver Miners", "DUST": "Gold & Silver Miners",
    "MU": "Technology", "NVDA": "Technology", "SPCX": "Technology",
}
NEW_ELEMENTS = {
    "Gold & Silver Miners": {"name": "Ore", "icon": "⛏", "color": "#c8a050"},
    "Agriculture": {"name": "Verdant", "icon": "🌾", "color": "#9acd50"},
}


def read_workbook(path: str) -> list:
    import openpyxl
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True)["Ticker Universe"]
    rows = []
    for r in ws.iter_rows(min_row=1, values_only=True):
        if not r or not r[1] or str(r[1]).strip().lower() == "ticker":
            continue
        rows.append({"group": str(r[0]).strip(), "ticker": str(r[1]).strip().upper(), "notes": (r[2] or "").strip()})
    return rows


def build(rows: list, extra: list, rh) -> tuple:
    c = game.cfg()
    syms = [r["ticker"] for r in rows] + [e for e in extra if e not in {r["ticker"] for r in rows}]
    group = {r["ticker"]: r["group"] for r in rows}
    notes = {r["ticker"]: r["notes"] for r in rows}
    for e in extra:
        group.setdefault(e, "Technology (discussed)")
    names = {}
    for i in range(0, len(syms), 20):
        for ins in rh.get_instruments_by_symbols(syms[i:i + 20]) or []:
            if ins:
                names[ins["symbol"].upper()] = ins.get("simple_name") or ins.get("name") or ""
    cls = classify.lookup(syms, rh, refresh=True)
    assets, csv_rows, missing = dict(c["assets"]), [], []
    for s in syms:
        k = cls.get(s, {})
        if k.get("source") == "no data":
            missing.append(s)
            continue
        sector = TICKER_SECTOR.get(s) or GROUP_SECTOR.get(group[s]) or k.get("sector", "Unclassified")
        old = assets.get(s, {})
        assets[s] = {**old,
                     "sectors": [sector] + [x for x in old.get("sectors", [])[1:] if x != sector],
                     "group": group[s],
                     "item_type": old.get("item_type") or k.get("item_type", "stock"),
                     "leveraged": bool(old.get("leveraged", k.get("leveraged"))),
                     "inverse": bool(old.get("inverse", k.get("inverse"))),
                     "dividend": bool(old.get("dividend", k.get("dividend"))),
                     "trades_24h": old.get("trades_24h"),
                     "enabled": old.get("enabled", True)}
        assets[s].pop("auto", None)
        csv_rows.append([sector, s, names.get(s, ""), group[s], notes.get(s) or "Imported from workbook"])
    return assets, csv_rows, missing


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--extra", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    import rh_individual.broker as broker
    broker.login()
    rows = read_workbook(a.path)
    extra = [x.strip().upper() for x in a.extra.split(",") if x.strip()]
    assets, csv_rows, missing = build(rows, extra, broker.rh)
    keep = {r[1] for r in csv_rows}
    dropped = sorted(set(game.cfg()["assets"]) - keep)
    print(f"{len(csv_rows)} tickers, {len({r[0] for r in csv_rows})} sectors; not on Robinhood: {missing or 'none'}; "
          f"dropped from the old universe: {dropped or 'none'}")
    if a.dry_run:
        for r in csv_rows:
            print("  ", r[:2], r[3])
        return 0
    with classify.UNIVERSE.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Sector", "Ticker", "Company_or_Fund", "Group", "Status"])
        w.writerows(csv_rows)
    c = game.cfg()
    (game.STATE / "config.before-universe-import.json").write_text(json.dumps(c, indent=2))
    c["assets"] = {s: assets[s] for s in sorted(keep)}
    for sec, el in NEW_ELEMENTS.items():
        c["elements"].setdefault(sec, el)
    game.CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    game.sync()
    print("universe.csv and config.assets updated (backup: state/config.before-universe-import.json)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
