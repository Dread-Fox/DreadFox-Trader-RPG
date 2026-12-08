"""Requests that need the user's yes: selling at a loss (the Oath otherwise forbids it).
The app shows them with buttons; nothing happens without the user's click (no reply = hold).
"""
import json
import uuid
from datetime import datetime, timezone

from dreadfox import game

F = game.STATE / "chat" / "loss_requests.json"


def _read() -> list:
    return json.loads(F.read_text()) if F.exists() else []


def _write(rows):
    F.parent.mkdir(parents=True, exist_ok=True)
    F.write_text(json.dumps(rows, indent=1))


def request(symbol: str, qty: int, reason: str, expires_utc: str | None = None) -> dict:
    rows = [r for r in _read() if r["symbol"] != symbol.upper()]
    item = {"id": "L-" + uuid.uuid4().hex[:6], "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "symbol": symbol.upper(), "qty": int(qty), "reason": reason, "expires": expires_utc}
    _write(rows + [item])
    return item


def pending() -> list:
    now = datetime.now(timezone.utc).isoformat()
    rows = [r for r in _read() if not r.get("expires") or r["expires"] > now]
    return rows


def resolve(rid: str):
    _write([r for r in _read() if r["id"] != rid])


def sell_at_loss(rid: str) -> dict:
    """USER ONLY (the app's button): sell the requested shares even below cost."""
    import rh_individual.broker as broker
    item = next(r for r in _read() if r["id"] == rid)
    broker.login()
    broker.ALLOW_LOSS = True
    tok = broker._SELLER.set("user")                    # the user's own approved sell (item shares included)
    try:
        q = broker.rh.get_quotes(item["symbol"])[0]
        bid = float(q.get("bid_price") or q.get("last_trade_price"))
        from dreadfox import ratchet
        if ratchet.market_open():
            res = broker.exit_market(item["symbol"], item["qty"], f"user approved a loss: {item['reason']}")
        else:                                            # after hours: limit at the bid, extended hours
            broker.cancel_sells(item["symbol"])
            res = broker.limit_sell(item["symbol"], item["qty"], bid, f"user approved a loss: {item['reason']}",
                                    extended=True, tif="gfd")
    finally:
        broker.ALLOW_LOSS = False
        broker._SELLER.reset(tok)
    resolve(rid)
    return res or {}
