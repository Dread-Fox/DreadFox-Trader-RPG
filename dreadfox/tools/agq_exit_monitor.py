"""One-off: walk the AGQ extended-hours sell toward the bid so it fills before 18:00 MT."""
import time, json
from datetime import datetime
import robin_stocks.robinhood as rh
import rh_individual.broker as b

from rh_individual.local_settings import get as local
ACCT, SYM, QTY = local("trading_account"), "AGQ", 100
steps = [("17:35", 29.65), ("17:45", 29.55), ("17:50", "bid")]
oid = open("/tmp/fox/agq_order_id").read().strip()
b.login()

def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)

def place(px):
    r = rh.order(SYM, QTY, "sell", limitPrice=px, account_number=ACCT, timeInForce="gfd",
                 extendedHours=True, market_hours="extended_hours")
    b.journal("SENT", action="sell_limit_extended", symbol=SYM, qty=QTY, limit=px,
              reason="reprice toward bid before 18:00 MT", response_id=r.get("id"), state=r.get("state"))
    log("placed", px, r.get("id"), r.get("state"), r.get("detail"))
    return r.get("id")

done = set()
while datetime.now().strftime("%H:%M") < "18:00":
    o = rh.get_stock_order_info(oid)
    st = o.get("state")
    if st == "filled":
        log("FILLED", o.get("cumulative_quantity"), "@", o.get("average_price"))
        b.journal("FILLED", symbol=SYM, order_id=oid, qty=o.get("cumulative_quantity"), avg=o.get("average_price"))
        break
    if st in ("rejected", "failed", "cancelled") and not o.get("cumulative_quantity", "0").startswith("0") is False:
        log("order", st, o.get("reject_reason")); 
    now = datetime.now().strftime("%H:%M")
    for t, px in steps:
        if now >= t and t not in done:
            done.add(t)
            q = rh.get_quotes(SYM)[0]
            bid = float(q["bid_price"])
            new = bid if px == "bid" else max(px, bid)
            filled = float(o.get("cumulative_quantity") or 0)
            if filled > 0:
                log("partially filled", filled, "; leaving order"); break
            rh.cancel_stock_order(oid)
            for _ in range(20):
                time.sleep(1)
                if rh.get_stock_order_info(oid).get("state") == "cancelled":
                    break
            log("cancelled", oid, "-> repricing to", new, "(bid", bid, ")")
            oid = place(round(new, 2))
            open("/tmp/fox/agq_order_id", "w").write(oid)
    time.sleep(15)
else:
    log("18:00 reached; final state", rh.get_stock_order_info(oid).get("state"))
