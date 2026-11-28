"""Dread Fox web game server (FastAPI). Phase 1: the battlefield.

Run (local only until the login phase exists):
    .venv/bin/python -m dreadfox.web.server            -> http://127.0.0.1:8787/battle
Battle data: live Level 2 via robin_stocks (view only). When the market has no
resting orders (closed), a demo book is shown and clearly labeled.
"""
import csv
import json
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from dreadfox import game
from dreadfox.web.battle import DEMO, DEMO_QUOTES, battle_from_book

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
app = FastAPI(title="Dread Fox", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

from fastapi import Request                       # noqa: E402
from fastapi.responses import Response            # noqa: E402
from dreadfox.web import auth                     # noqa: E402


@app.middleware("http")
async def password_gate(request: Request, call_next):
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")
    if not auth.check(request.headers.get("authorization"), ip):
        if auth.locked_out(ip):
            return Response("Too many attempts; try again in 15 minutes.", status_code=429)
        return Response("Dread Fox: login required", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="Dread Fox (dev)", charset="UTF-8"'})
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.get("/")
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/battle")

_cache: dict = {}            # symbol -> (t, payload); throttles robin_stocks to ~1 call / 2 s / symbol
_logged_in = False


def _rh():
    global _logged_in
    import robin_stocks.robinhood as rh
    import rh_individual.broker as broker
    if not _logged_in:
        broker.login()
        _logged_in = True
    return rh


def _tickers() -> list:
    held = []
    acct = game.STATE / "account.json"
    if acct.exists():
        held = [p["symbol"] for p in json.loads(acct.read_text()).get("positions", [])]
    uni = [r["Ticker"] for r in csv.DictReader(open(game.HERE / "universe.csv"))]
    lim = json.loads((game.STATE / "limits.json").read_text()).get("allowlist", []) if \
        (game.STATE / "limits.json").exists() else []
    out = []
    for group, syms in (("held", held), ("hunting", lim), ("universe", uni)):
        for s in syms:
            if s not in [o["symbol"] for o in out]:
                out.append({"symbol": s, "group": group})
    return out


@app.get("/battle")
def battle_page():
    return FileResponse(STATIC / "battle.html")


@app.get("/api/tickers")
def tickers():
    return _tickers()


@app.get("/api/battle/{symbol}")
def battle(symbol: str, demo: bool = False):
    symbol = symbol.upper()
    if symbol not in {t["symbol"] for t in _tickers()} | set(DEMO):
        raise HTTPException(404, "unknown ticker")
    now = time.time()
    hit = _cache.get((symbol, demo))
    if hit and now - hit[0] < 2:
        return hit[1]
    cfg = game.cfg()
    if demo:
        payload = {**battle_from_book(symbol, DEMO.get(symbol, DEMO["AGQ"]), DEMO_QUOTES.get(symbol), cfg),
                   "source": "demo"}
    else:
        try:
            rh = _rh()
            book = rh.get_pricebook_by_symbol(symbol) or {}
            quote = (rh.get_quotes(symbol) or [None])[0]
            payload = {**battle_from_book(symbol, book, quote, cfg), "source": "live"}
        except Exception as e:                      # keep the page alive; say what happened
            payload = {"symbol": symbol, "status": "error", "reason": f"{type(e).__name__}: {e}",
                       "bulls": [], "bears": [], "source": "live"}
        if payload["status"] != "ok" and symbol in DEMO:
            payload = {**battle_from_book(symbol, DEMO[symbol], DEMO_QUOTES[symbol], cfg),
                       "source": "demo", "live_reason": payload.get("reason")}
    _cache[(symbol, demo)] = (now, payload)
    return payload


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8787, log_level="warning")   # local only (no login yet)


if __name__ == "__main__":
    main()
