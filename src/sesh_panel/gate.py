"""A loopback port that answers checked JSON requests for one turn."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading


class Handler(BaseHTTPRequestHandler):
    def answer(self, request):
        """Return the reply as bytes. ValueError and TypeError become error replies."""
        raise NotImplementedError

    def do_POST(self):
        try:
            if self.headers.get("Origin"):
                raise ValueError("Browser requests are refused")
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= 1_000_000:
                raise ValueError("Invalid request size")
            request = json.loads(self.rfile.read(size))
            if not isinstance(request, dict):
                raise ValueError("Send a JSON object")
            reply = self.answer(request)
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
def serve(handler, port=None, **settings):
    """Yield the port: `port` if free, else another. `settings` go on the server."""
    if port:
        # Address reuse lets a bind succeed beside a listener on all interfaces.
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                port = None
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port or 0), handler)
    except OSError:
        if not port:
            raise
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    for name, value in settings.items():
        setattr(server, name, value)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
