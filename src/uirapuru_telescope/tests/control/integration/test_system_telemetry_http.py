"""src/uirapuru_telescope/tests/control/integration/test_system_telemetry_http.py

Monitor with system telemetry + dashboard (Fase 6-item 1): ``GET /system``
and the dashboard HTML, plus a TCP receiver round-trip for host-pushed
telemetry (``tcp_listen`` channel).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime

from uirapuru_control.adapters.http_metrics import HttpMetricsServer
from uirapuru_control.adapters.system_clock import SystemClock
from uirapuru_control.adapters.system_telemetry_receiver import (
    SystemTelemetryReceiver,
    send_system_sample,
)
from uirapuru_control.application.metrics import MetricsStore
from uirapuru_control.application.system_telemetry import SystemTelemetryStore
from uirapuru_control.domain.models import SystemSample

_BASE = datetime(2026, 9, 4, 12, 0, 0)


def _fetch(url: str) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=2) as response:
        return response.status, response.read()


def _fetch_json(url: str) -> tuple[int, dict[str, object]]:
    code, raw = _fetch(url)
    return code, json.loads(raw.decode("utf-8"))


def _wait_healthy(base: str) -> bool:
    deadline = time.time() + 5.0
    while time.time() < deadline:
        try:
            code, _ = _fetch(f"{base}/health")
            if code == 200:
                return True
        except (urllib.error.URLError, ConnectionError):
            pass
        time.sleep(0.02)
    return False


def test_system_endpoint_and_dashboard() -> None:
    system = SystemTelemetryStore()
    system.record(
        SystemSample(host="skarab_01", utc=_BASE, cpu_percent=12.5, disk_total_bytes=1 << 30)
    )
    server = HttpMetricsServer(
        MetricsStore(SystemClock()), host="127.0.0.1", port=0, system_store=system
    )
    server.start()
    try:
        base = f"http://127.0.0.1:{server.port}"
        assert _wait_healthy(base)

        code, body = _fetch_json(f"{base}/system")
        assert code == 200
        assert body["hosts"]["skarab_01"]["cpu_percent"] == 12.5  # type: ignore[index]

        code, raw = _fetch(f"{base}/")
        assert code == 200
        assert b"dashboard" in raw
    finally:
        server.stop()


def test_receiver_roundtrip() -> None:
    store = SystemTelemetryStore()
    receiver = SystemTelemetryReceiver(store, host="127.0.0.1", port=0)
    receiver.start()
    try:
        send_system_sample(
            "127.0.0.1",
            receiver.port,
            SystemSample(host="skarab_controller", utc=_BASE, cpu_percent=7.0),
        )
        deadline = time.time() + 5.0
        while "skarab_controller" not in store.snapshot() and time.time() < deadline:
            time.sleep(0.02)
        sample = store.snapshot().get("skarab_controller")
        assert sample is not None
        assert sample.cpu_percent == 7.0
    finally:
        receiver.stop()
