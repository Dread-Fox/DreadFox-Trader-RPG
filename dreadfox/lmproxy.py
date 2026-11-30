"""A small local bridge between Claude Code (the Fox's harness) and a local model server (LM Studio / Ollama).

Claude Code speaks the Anthropic Messages API; LM Studio and Ollama accept it too, but some models' chat
templates are stricter than Claude (e.g. Qwen's: "System message must be at the beginning"). This bridge
rewrites each request into the plain shape such templates accept, then streams the answer back untouched:
  - every system text (top-level and any stray system-role turn) becomes ONE system prompt at the start
  - cache_control markers and other Anthropic-only extras are dropped
It listens on 127.0.0.1 only. Started on demand by dreadfox.brain when a local provider is chosen.

  .venv/bin/python -m dreadfox.lmproxy --upstream http://127.0.0.1:1234 [--port 1240] [--log]
"""
import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

from dreadfox import game

LOG = game.STATE / "lmproxy_last.json"
DROP_KEYS = ("cache_control", "citations")


def _clean(obj):
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items() if k not in DROP_KEYS}
    if isinstance(obj, list):
        return [_clean(x) for x in obj]
    return obj


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def normalize(body: dict) -> dict:
    """Anthropic request -> the plain shape strict local chat templates accept."""
    body = _clean(body)
    sys_parts = []
    if body.get("system"):
        sys_parts.append(_text(body["system"]))
    msgs = []
    for m in body.get("messages") or []:
        if m.get("role") == "system":                      # never valid mid-conversation for these templates
            sys_parts.append(_text(m.get("content")))
            continue
        c = m.get("content")
        if isinstance(c, list):                            # drop empty text blocks (some templates choke on them)
            c = [b for b in c if not (isinstance(b, dict) and b.get("type") == "text" and not b.get("text"))]
            if not c:
                c = [{"type": "text", "text": "(continue)"}]
        if msgs and msgs[-1]["role"] == m["role"] and isinstance(c, list) and isinstance(msgs[-1]["content"], list):
            msgs[-1]["content"] += c                        # merge same-role neighbours
        else:
            msgs.append({"role": m["role"], "content": c})
    if msgs and msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "(start)"})
    if sys_parts:
        body["system"] = "\n\n".join(p for p in sys_parts if p)
    body["messages"] = msgs
    for k in ("metadata", "context_management", "mcp_servers", "container", "betas"):
        body.pop(k, None)
    return body


class Handler(BaseHTTPRequestHandler):
    upstream = "http://127.0.0.1:1234"
    log = False
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _relay(self, method: str):
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n) if n else b""
        path = self.path.split("?")[0]
        if method == "POST" and path.endswith("/messages") and raw:
            try:
                body = json.loads(raw)
                fixed = normalize(body)
                if self.log:
                    LOG.write_text(json.dumps({"in": body, "out": fixed}, indent=1)[:2_000_000])
                raw = json.dumps(fixed).encode()
            except ValueError:
                pass
        hdr = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length", "accept-encoding")}
        try:
            r = requests.request(method, self.upstream + self.path, data=raw or None, headers=hdr, stream=True,
                                 timeout=(10, 1800))
        except requests.RequestException as e:
            msg = json.dumps({"type": "error", "error": {"type": "api_error",
                                                         "message": f"local model server not reachable: {e}"}}).encode()
            self.send_response(502)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        self.send_response(r.status_code)
        for k, v in r.headers.items():
            if k.lower() not in ("content-length", "transfer-encoding", "connection", "content-encoding"):
                self.send_header(k, v)
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        try:
            for chunk in r.iter_content(chunk_size=None):
                if chunk:
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        self._relay("POST")

    def do_GET(self):
        self._relay("GET")


def serve(upstream: str, port: int, log: bool = False):
    Handler.upstream, Handler.log = upstream.rstrip("/"), log
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.serve_forever()


def ensure(upstream: str, port: int = 1240) -> str:
    """Make sure a bridge to `upstream` runs on `port`; returns its URL."""
    url = f"http://127.0.0.1:{port}"
    try:
        requests.get(url + "/v1/models", timeout=2)
        return url
    except requests.RequestException:
        pass
    import subprocess
    subprocess.Popen([sys.executable, "-m", "dreadfox.lmproxy", "--upstream", upstream, "--port", str(port)],
                     cwd=game.STATE.parent.parent, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        time.sleep(0.2)
        try:
            requests.get(url + "/v1/models", timeout=2)
            return url
        except requests.RequestException:
            continue
    raise RuntimeError("could not start the local-model bridge")


def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--upstream", default="http://127.0.0.1:1234")
    p.add_argument("--port", type=int, default=1240)
    p.add_argument("--log", action="store_true", help="keep the last request (in and out) in state/lmproxy_last.json")
    a = p.parse_args(argv)
    serve(a.upstream, a.port, a.log)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
