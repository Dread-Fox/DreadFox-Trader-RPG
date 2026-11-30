"""The app's live poller: the account straight from Robinhood every few seconds, so the Overview is current
between the Fox's runs (positions, cash, live prices incl. extended/overnight, the Brink Ward).

Buying power (mana) is left as the Fox's last Robinhood connector reading: robin_stocks reports a different
buying-power figure than the Robinhood app, so mixing them would make mana jump.

  .venv/bin/python -m dreadfox.live          (one poll, prints the result)
"""
import sys

from dreadfox import game


def poll() -> dict:
    import rh_individual.broker as broker
    a = broker.live_account()
    game.write_account({"account": a["account"], "cash": a["cash"], "positions": a["positions"]})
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
