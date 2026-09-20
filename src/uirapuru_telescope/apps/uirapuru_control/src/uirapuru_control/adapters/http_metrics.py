"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/http_metrics.py

HTTP metrics/monitor server implementing :class:`MetricsServerPort` with the
standard library (no framework dependency, D4).

Endpoints (JSON), consumed by the Dashboard via polling:
- ``GET /status`` — the accumulated :class:`MetricsSnapshot` (state +
  telemetry).
- ``GET /health`` — liveness probe.
- ``GET /system`` — latest host system telemetry (disk/mem/cpu/traffic).
- ``GET /`` — minimal dashboard HTML polling the endpoints above.

The server runs in a daemon thread; :meth:`HttpMetricsServer.stop` performs a
clean shutdown and releases the port.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from uirapuru_control.application.system_telemetry import SystemTelemetryStore
from uirapuru_control.ports.metrics import MetricsStorePort

_DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="2">
<title>uirapuru_control dashboard</title></head>
<body>
<h1>uirapuru_control dashboard</h1>
<pre id="status">loading /status...</pre>
<pre id="system">loading /system...</pre>
<script>
fetch('/status').then(r => r.json()).then(j => {
  document.getElementById('status').textContent = JSON.stringify(j, null, 2);
});
fetch('/system').then(r => r.json()).then(j => {
  document.getElementById('system').textContent = JSON.stringify(j, null, 2);
});
</script>
</body></html>"""


def _make_handler(
    store: MetricsStorePort, system_store: SystemTelemetryStore | None
) -> type[BaseHTTPRequestHandler]:
    class MetricsHandler(BaseHTTPRequestHandler):
        """Serves /status, /health, /system and the dashboard."""

        def do_GET(self) -> None:  # noqa: N802 (http.server API name)
            if self.path in ("/status", "/status/"):
                payload: dict[str, Any] = store.snapshot().model_dump(mode="json")
                self._send_json(200, payload)
            elif self.path in ("/health", "/health/"):
                self._send_json(200, {"status": "ok"})
            elif self.path in ("/system", "/system/"):
                hosts = (
                    {
                        host: sample.model_dump(mode="json")
                        for host, sample in system_store.snapshot().items()
                    }
                    if system_store is not None
                    else {}
                )
                self._send_json(200, {"hosts": hosts})
            elif self.path in ("/", ""):
                self._send_html(_DASHBOARD_HTML)
            else:
                self._send_json(404, {"error": "not found"})

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            """Silence the default per-request logging."""
            del format, args

        def _send(self, code: int, content_type: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, sort_keys=True).encode("utf-8")
            self._send(code, "application/json", body)

        def _send_html(self, html: str) -> None:
            self._send(200, "text/html; charset=utf-8", html.encode("utf-8"))

    return MetricsHandler


class HttpMetricsServer:
    """Serves the metrics store over HTTP in a daemon thread."""

    def __init__(
        self,
        store: MetricsStorePort,
        host: str = "127.0.0.1",
        port: int = 9100,
        system_store: SystemTelemetryStore | None = None,
    ) -> None:
        self._store = store
        self._host = host
        self._port = port
        self._system_store = system_store
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        """Actual bound port (useful when ``port=0`` selects an ephemeral one)."""
        if self._httpd is None:
            raise RuntimeError("server is not started")
        return int(self._httpd.server_address[1])

    def start(self) -> None:
        """Start serving in a daemon thread (non-blocking)."""
        handler = _make_handler(self._store, self._system_store)
        self._httpd = ThreadingHTTPServer((self._host, self._port), handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop serving and release the listening port."""
        if self._httpd is None:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        self._httpd = None
        self._thread = None
