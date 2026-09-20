"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/system_telemetry_receiver.py

TCP receiver for host system telemetry (Fase 6): remote hosts (e.g. the
SKARAB controller machine) push JSON ``SystemSample`` lines to the monitor's
``tcp_listen`` channel; each line is recorded into a
:class:`SystemTelemetryStore`.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import socket
import socketserver
import threading

from uirapuru_control.application.system_telemetry import SystemTelemetryStore
from uirapuru_control.domain.models import SystemSample

Handler = socketserver.StreamRequestHandler


def _make_handler(store: SystemTelemetryStore) -> type[Handler]:
    class SystemSampleHandler(socketserver.StreamRequestHandler):
        """Reads newline-delimited JSON system samples into ``store``."""

        def handle(self) -> None:
            for raw in self.rfile:
                if not raw:
                    break
                try:
                    sample = SystemSample.model_validate_json(raw)
                except Exception:
                    continue
                store.record(sample)

    return SystemSampleHandler


class SystemTelemetryReceiver:
    """Serves the TCP channel where hosts push system telemetry."""

    def __init__(self, store: SystemTelemetryStore, host: str = "127.0.0.1", port: int = 0) -> None:
        self._store = store
        self._host = host
        self._port = port
        self._server: socketserver.ThreadingTCPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        """Actual bound port (useful when ``port=0``)."""
        if self._server is None:
            raise RuntimeError("receiver is not started")
        return int(self._server.server_address[1])

    def start(self) -> None:
        """Start serving in a daemon thread (non-blocking)."""
        self._server = socketserver.ThreadingTCPServer(
            (self._host, self._port), _make_handler(self._store)
        )
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop serving and release the port."""
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._server = None
        self._thread = None


def send_system_sample(host: str, port: int, sample: SystemSample, timeout_s: float = 2.0) -> None:
    """Push one JSON system sample to a receiver (client side)."""
    payload = sample.model_dump_json().encode("utf-8") + b"\n"
    with socket.create_connection((host, port), timeout=timeout_s) as conn:
        conn.sendall(payload)
