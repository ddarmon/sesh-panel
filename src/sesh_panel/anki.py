"""Read-only gate to AnkiConnect, which itself also edits and deletes cards."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
import urllib.request

UPSTREAM = "http://127.0.0.1:8765"
# `multi` stays out: it can carry any other action.
ACTIONS = (
    "version",
    "deckNames",
    "findNotes",
    "notesInfo",
    "findCards",
    "cardsInfo",
    "getTags",
    "modelNames",
    "modelFieldNames",
    "getIntervals",
    "getReviewsOfCards",
)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            if self.headers.get("Origin"):
                raise ValueError("Browser requests are refused")
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= 1_000_000:
                raise ValueError("Invalid request size")
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict) or request.get("action") not in ACTIONS:
                raise ValueError("Read-only. Allowed actions: " + ", ".join(ACTIONS))
            # Rebuilt from the parsed request, so Anki sees only what was checked.
            body = {
                "action": request["action"],
                "version": request.get("version", 6),
                "params": request.get("params") or {},
            }
            upstream = urllib.request.Request(
                self.server.upstream,
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(upstream, timeout=30) as response:
                reply = response.read()
        except OSError:
            reply = json.dumps(
                {"result": None, "error": "Cannot reach Anki. Is it open?"}
            ).encode()
        except (ValueError, TypeError) as exc:
            reply = json.dumps({"result": None, "error": str(exc)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args):
        pass


@contextmanager
def gate(upstream=UPSTREAM, port=None):
    """Serve on loopback for one turn and yield the port: `port` if free, else another."""
    if port:
        # Address reuse lets a bind succeed beside a listener on all interfaces.
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                port = None
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port or 0), Handler)
    except OSError:
        if not port:
            raise
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.upstream = upstream
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
