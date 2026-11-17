"""Tiny internal HTTP exporter used by the standalone outbox worker."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.v2.observability.metrics import collect_outbox_snapshot


def start_metrics_server(host, port, registry, session_factory, clock):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - stdlib handler API
            if self.path != "/metrics":
                self.send_error(404)
                return
            try:
                snapshot = collect_outbox_snapshot(session_factory, clock.now())
                body = registry.render(outbox=snapshot).encode("utf-8")
                status = 200
            except Exception:
                body = b"metrics unavailable\n"
                status = 503
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer((host, port), Handler)
    thread = threading.Thread(target=server.serve_forever, name="salus-worker-metrics", daemon=True)
    thread.start()
    return server, thread
