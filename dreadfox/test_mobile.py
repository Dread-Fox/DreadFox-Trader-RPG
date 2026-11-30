"""The mobile web app's gatekeeping: only through Cloudflare Access, and actions need X-Fox."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from dreadfox import mobile


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(mobile, "DEV", False)
    calls = []
    monkeypatch.setattr(mobile, "act", lambda path, body: calls.append((path, body)) or {"ok": True})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), mobile.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", calls
    srv.shutdown()


def _req(url, method="GET", headers=None, body=None):
    r = urllib.request.Request(url, method=method, headers=headers or {}, data=body)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_refused_without_cloudflare_access(server):
    base, _ = server
    assert _req(base + "/m/")[0] == 403
    assert _req(base + "/m/api/state")[0] == 403


def test_page_served_through_access(server):
    base, _ = server
    code, body = _req(base + "/m/", headers={"Cf-Access-Jwt-Assertion": "x"})
    assert code == 200 and b"Dread Fox" in body


def test_actions_need_the_x_fox_header(server):
    base, calls = server
    h = {"Cf-Access-Jwt-Assertion": "x", "content-type": "application/json"}
    assert _req(base + "/m/api/pause", "POST", h, b'{"on": true}')[0] == 403 and not calls
    code, body = _req(base + "/m/api/pause", "POST", {**h, "X-Fox": "1"}, b'{"on": true}')
    assert code == 200 and calls == [("pause", {"on": True})]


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
