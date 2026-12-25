"""orfeo-brain: Knight's brain on Gemini (agy), speaking the same HTTP run API as Hermes.

The app (HermesClient.swift) can't tell the difference: /health, /v1/models, /v1/runs, /v1/runs/<id>,
/v1/runs/<id>/events (SSE), /v1/runs/<id>/stop. All but /health need `Authorization: Bearer <API_SERVER_KEY>`.
Beyond Hermes: POST /v1/runs takes the app's own `run_id` (the same id is the same run) and `background` (song imports,
which run beside the chats); GET /v1/runs?ids=a,b answers several at once; GET /v1/runs/<id>/wait answers when it is over.
"""
import hmac
import json
import os
import re
import socket
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .runs import TERMINAL, Store

VERSION = "2.3.0"
RUN_ID = re.compile(r"run_[A-Za-z0-9_-]{16,64}")
WAIT_SECONDS = 50 * 60
HOME = os.environ.get("ORFEO_BRAIN_HOME", os.path.expanduser("~/orfeo-brain"))
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env(path):
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    store = None
    key = ""

    def log_message(self, fmt, *a):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % a))

    body_read = False

    def send(self, code, obj):
        body = json.dumps(obj).encode()
        # A request body nobody read would be parsed as the next request on this connection.
        unread = not self.body_read and (self.headers.get("Transfer-Encoding")
                                         or (self.headers.get("Content-Length") or "0").strip() != "0")
        self.body_read = False
        self.send_response(code)
        if unread:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authed(self):
        got = self.headers.get("Authorization", "")
        ok = bool(self.key) and hmac.compare_digest(got.encode(), f"Bearer {self.key}".encode())
        if not ok:
            self.send(401, {"error": {"message": "invalid API key", "type": "auth"}})
        return ok

    def body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or self.headers.get("Transfer-Encoding"):
                return None
            self.body_read = True
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return None

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")
        if path == "/health":
            return self.send(200, {"status": "ok", "platform": "orfeo-brain", "version": VERSION})
        if not self.authed():
            return
        if path == "/v1/models":
            return self.send(200, {"object": "list", "data": [
                {"id": "hermes-knight", "object": "model", "owned_by": "orfeo-brain"}]})
        if path == "/v1/stats":
            return self.send(200, self.store.stats())
        if path == "/v1/runs":
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            found = [self.store.get(i) for i in ",".join(query.get("ids", [])).split(",")[:200] if i]
            return self.send(200, {"runs": [run.view() for run in found if run]})
        m = re.fullmatch(r"/v1/runs/([\w-]+)(/events|/wait)?", path)
        if not m:
            return self.send(404, {"error": {"message": "not found"}})
        run = self.store.get(m.group(1))
        if not run:
            return self.send(404, {"error": {"message": "no such run"}})
        if m.group(2) == "/wait":
            return self.wait(run)
        if m.group(2):
            return self.stream(run)
        return self.send(200, run.view())

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        if not self.authed():
            return
        if path == "/v1/runs":
            b = self.body()
            if not isinstance(b, dict) or not str(b.get("input") or "").strip():
                return self.send(400, {"error": {"message": "input is required"}})
            text = b["input"] if isinstance(b["input"], str) else json.dumps(b["input"])
            run_id = b.get("run_id")
            if run_id is not None and not (isinstance(run_id, str) and RUN_ID.fullmatch(run_id)):
                return self.send(400, {"error": {"message": "run_id must be run_ and 16 to 64 letters or digits"}})
            run = self.store.start(str(b.get("session_id") or "default"), text, run_id, b.get("background") is True)
            return self.send(202, {"run_id": run.id, "status": run.status})
        m = re.fullmatch(r"/v1/runs/([\w-]+)/stop", path)
        if m:
            run = self.store.get(m.group(1))
            if not run:
                return self.send(404, {"error": {"message": "no such run"}})
            self.store.stop(run)
            return self.send(200, {"run_id": run.id, "status": "stopping"})
        return self.send(404, {"error": {"message": "not found"}})

    def wait(self, run):
        """Answers with the run once it is over. A space every 15 s keeps the connection open (JSON allows them), so
        iOS can hold this request for a closed app and wake it when the answer comes."""
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        until = time.monotonic() + WAIT_SECONDS
        try:
            while not run.wait(15) and time.monotonic() < until:
                self.wfile.write(b" ")
                self.wfile.flush()
            self.wfile.write(json.dumps(run.view()).encode())
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    def stream(self, run):
        """SSE: replay every event from the start, then follow live; ping every 15 s; end with [DONE]."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        sent = 0
        try:
            while True:
                with run.cond:
                    if sent >= len(run.events) and run.status not in TERMINAL:
                        run.cond.wait(timeout=15)
                    batch = run.events[sent:]
                    done = run.status in TERMINAL
                if batch:
                    for ev in batch:
                        self.wfile.write(f"event: {ev.get('event', 'message')}\ndata: {json.dumps(ev)}\n\n".encode())
                    sent += len(batch)
                elif not done:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
                if done and sent >= len(run.events):
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return
        except (BrokenPipeError, ConnectionResetError):
            return


def main():
    load_env(os.path.join(HOME, ".env"))
    host = os.environ.get("ORFEO_BRAIN_HOST", "127.0.0.1")
    port = int(os.environ.get("ORFEO_BRAIN_PORT", "8650"))
    Handler.key = os.environ.get("API_SERVER_KEY", "")
    if not Handler.key:
        sys.exit("API_SERVER_KEY is missing (put it in %s/.env)" % HOME)
    workspace = os.environ.get("ORFEO_BRAIN_WORKSPACE", os.path.join(HERE, "workspace"))
    tools_dir = os.environ.get("ORFEO_BRAIN_TOOLS", os.path.join(HOME, "bin"))
    Handler.store = Store(os.path.join(HOME, "data"), workspace, tools_dir)
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    print(f"orfeo-brain {VERSION} on http://{host}:{port} (workspace {workspace})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
