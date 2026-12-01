"""The app's live poller: the account straight from Robinhood every few seconds, so the Overview is current
between the Fox's runs (positions, cash, live prices incl. extended/overnight, the Brink Ward).

Mana on screen is a LIVE ESTIMATE of the Robinhood app's buying power (with margin): 4x the live "without margin"
figure (buying_power_live). The Fox's own sizing keeps using the exact connector reading from his runs (buying_power).

  .venv/bin/python -m dreadfox.live          (one poll, prints the result)
"""
import sys

from dreadfox import game


def poll() -> dict:
    import rh_individual.broker as broker
    a = broker.live_account()
    from datetime import datetime, timezone
    extra = {}
    if a.get("buying_power_est") is not None:            # display only: the Fox's sizing keeps the connector figure
        extra = {"buying_power_live": a["buying_power_est"],
                 "buying_power_live_ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    game.write_account({"account": a["account"], "cash": a["cash"], "positions": a["positions"],
                        "pending_deposits": a.get("pending_deposits", 0.0), **extra})
    try:
        from dreadfox import wards
        wards.live_status(a)
    except Exception:
        pass
    return a


def interval_s() -> float:
    return max(5.0, float(game.cfg().get("app", {}).get("live_refresh_s", 15)))


if __name__ == "__main__":
    r = poll()
    print(f"cash {r['cash']:,.2f} · total {r['total_value']:,.2f} · "
          + ", ".join(f"{p['symbol']} x{p['qty']:g} @ {p['price']:,.2f}" for p in r["positions"]))
    sys.exit(0)
