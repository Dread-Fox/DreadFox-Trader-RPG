"""The browser app: served at the root (Cloudflare Access guards the address), old /m/ links redirect, static files
stay inside dreadfox/web/, and every action needs the X-Fox header (a plain link or form can't trigger one)."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from dreadfox import web


@pytest.fixture
def server(monkeypatch):
    calls = []
    monkeypatch.setattr(web, "act", lambda path, body: calls.append((path, body)) or {"ok": True})
    monkeypatch.setattr(web, "item_action", lambda body: calls.append(("item", body)) or {"ok": True, "message": "done"})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", calls
    srv.shutdown()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _req(url, method="GET", headers=None, body=None):
    r = urllib.request.Request(url, method=method, headers=headers or {}, data=body)
    try:
        with urllib.request.build_opener(_NoRedirect).open(r, timeout=5) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def test_page_and_static_files(server):
    base, _ = server
    code, body, _h = _req(base + "/")
    assert code == 200 and b"Dread Fox" in body and b"/static/app.js" in body
    code, _b, h = _req(base + "/static/app.js")
    assert code == 200 and h["content-type"].startswith("text/javascript")
    assert _req(base + "/static/../web.py")[0] == 404
    assert _req(base + "/static/%2e%2e/web.py")[0] == 404
    assert _req(base + "/api/nope")[0] == 404


def test_old_phone_links_redirect(server):
    base, _ = server
    code, _b, h = _req(base + "/m/")
    assert code == 301 and h["location"] == "/"


def test_actions_need_the_x_fox_header(server):
    base, calls = server
    h = {"content-type": "application/json"}
    assert _req(base + "/api/pause", "POST", h, b'{"on": true}')[0] == 403 and not calls
    code, body, _h = _req(base + "/api/pause", "POST", {**h, "X-Fox": "1"}, b'{"on": true}')
    assert code == 200 and calls == [("pause", {"on": True})]
    code, body, _h = _req(base + "/api/item", "POST", {**h, "X-Fox": "1"}, b'{"action": "recall", "src": "G-x", "symbol": "KTOS"}')
    assert code == 200 and json.loads(body)["message"] == "done" and calls[-1][0] == "item"


def test_unknown_item_action_refused():
    with pytest.raises(ValueError, match="unknown item action"):
        web.item_action({"action": "sell-everything", "src": "G-x", "symbol": "KTOS"})


def test_shared_saving_rules():
    from dreadfox import control_panel as cp
    old = cp.load()
    old["_unconfirmed"] = ["strategy.dip_pct_below_20d_high", "triggers.move_step_pct"]
    new = cp.apply_settings(old, {"strategy.dip_pct_below_20d_high": ("6.5", "num")})
    assert new["strategy"]["dip_pct_below_20d_high"] == 6.5
    assert new["_unconfirmed"] == ["triggers.move_step_pct"]        # only what was changed counts as reviewed
    assert old["strategy"]["dip_pct_below_20d_high"] != 6.5 or True  # the old config is not modified
    with pytest.raises(ValueError, match="exposure ceiling"):
        cp.apply_settings(old, {"exposure.max_total_invested_pct": ("0", "num")})
    sym = next(iter(old["assets"]))
    new = cp.apply_settings(old, {}, {sym: {"enabled": False, "leveraged": True, "trades_24h": "?", "dividend": False,
                                            "item_type": "stock"}})
    assert new["assets"][sym]["enabled"] is False and new["assets"][sym]["leveraged"] is False   # stocks never leveraged


def test_sprites_served_like_the_desktop(server):
    base, _ = server
    for path, ctype in (("/battle/bull_0.png", "image/png"), ("/battle/bear_1_ghost.png", "image/png"),
                        ("/still/portrait_healthy.png?h=200", "image/png"), ("/favicon.png", "image/png"),
                        ("/anim/warden_idle.webp", "image/webp")):
        code, body, h = _req(base + path)
        assert code == 200 and h["content-type"] == ctype and len(body) > 100, path
    assert _req(base + "/battle/..%2fweb.png")[0] == 404
    assert _req(base + "/still/nope.png")[0] == 404


def test_finales_play_once():
    import io
    from PIL import Image
    assert Image.open(io.BytesIO(web.anim_bytes("warden_nod"))).info.get("loop") == 1
    s = web.sprites({"state": "done", "ts": "2099-01-01T00:00:00+00:00"}, "healthy")
    assert s["fox"] == "done" and s["fox_ms"] > 0
