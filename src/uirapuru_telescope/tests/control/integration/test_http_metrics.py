"""src/uirapuru_telescope/tests/control/integration/test_http_metrics.py

HTTP metrics server (Fase 4): /status and /health endpoints, the scheduler
feeding the store while running (state ACQUIRING -> COMPLETED), and a clean
shutdown that releases the port.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest

from uirapuru_control.adapters.http_metrics import HttpMetricsServer
from uirapuru_control.adapters.system_clock import SystemClock
from uirapuru_control.application.metrics import MetricsStore
from uirapuru_control.application.scheduler import Scheduler
from uirapuru_control.domain.models import (
    AcquisitionSpec,
    ObservationRequest,
    TelemetrySample,
    build_acquisition_spec,
)
from uirapuru_control.domain.states import ControlState

_BASE = datetime(2026, 9, 4, 0, 0, 0)


class PacingTelemetry:
    """Yields a streaming sample with frames on every poll."""

    def open(self) -> None:
        pass

    def poll(self, timeout_s: float) -> TelemetrySample:
        del timeout_s
        return TelemetrySample(utc=_BASE, frames=2, link_ok=True)

    def close(self) -> None:
        pass


class FakeProcess:
    def __init__(self) -> None:
        self.stopped = False

    def stop(self, timeout_s: float) -> None:
        del timeout_s
        self.stopped = True

    def kill(self) -> None:
        self.stopped = True

    def poll(self) -> int | None:
        return None  # always running until stopped


class FakeLauncher:
    def __init__(self, process: FakeProcess) -> None:
        self.process = process
        self.spawned: list[AcquisitionSpec] = []

    def spawn(self, spec: AcquisitionSpec) -> FakeProcess:
        self.spawned.append(spec)
        return self.process


class FakeController:
    def configure(self, config: object) -> bool:
        del config
        return True


def _get_json(url: str) -> tuple[int, dict[str, Any]]:
    with urllib.request.urlopen(url, timeout=2) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_status_and_health_endpoints() -> None:
    store = MetricsStore(SystemClock())
    server = HttpMetricsServer(store, host="127.0.0.1", port=0)
    server.start()
    try:
        assert _wait_until(_healthy(server))
        status_code, status = _get_json(f"http://127.0.0.1:{server.port}/status")
        assert status_code == 200
        assert status["state"] == "idle"
        assert status["total_frames"] == 0
    finally:
        server.stop()


def test_scheduler_feeds_status_while_running() -> None:
    store = MetricsStore(SystemClock())
    server = HttpMetricsServer(store, host="127.0.0.1", port=0)
    server.start()

    scheduler = Scheduler(
        controller=FakeController(),
        launcher=FakeLauncher(FakeProcess()),
        telemetry=PacingTelemetry(),
        clock=SystemClock(),
        poll_interval_s=0.02,
        stop_timeout_s=1.0,
        metrics=store,
    )
    request = ObservationRequest(name="obs-http", duration_s=0.0)
    spec = build_acquisition_spec(request, output_path="/tmp/obs-http.hdf")
    results: list = []

    def _run() -> None:
        results.append(scheduler.run_observation(request, spec))

    thread = threading.Thread(target=_run)
    try:
        thread.start()
        assert _wait_until(lambda: scheduler.state is ControlState.ACQUIRING)

        base = f"http://127.0.0.1:{server.port}/status"
        assert _wait_until(lambda: _frames_gt_zero(base))
        _, while_status = _get_json(base)
        assert while_status["state"] == "acquiring"
        assert while_status["observation"] == "obs-http"
        assert while_status["total_frames"] > 0

        scheduler.request_stop()
        thread.join(timeout=5)
        assert not thread.is_alive()

        _, final_status = _get_json(base)
        assert final_status["state"] == "completed"
    finally:
        scheduler.request_stop()
        if thread.is_alive():
            thread.join(timeout=2)
        server.stop()


def test_clean_shutdown_releases_port() -> None:
    store = MetricsStore(SystemClock())
    server = HttpMetricsServer(store, host="127.0.0.1", port=0)
    server.start()
    assert _wait_until(_healthy(server))
    port = server.port
    server.stop()

    url = f"http://127.0.0.1:{port}/health"
    with pytest.raises((urllib.error.URLError, ConnectionError)):
        _get_json(url)


def _healthy(server: HttpMetricsServer) -> Callable[[], bool]:
    url = f"http://127.0.0.1:{server.port}/health"

    def _check() -> bool:
        try:
            code, body = _get_json(url)
            return code == 200 and body.get("status") == "ok"
        except (urllib.error.URLError, ConnectionError):
            return False

    return _check


def _frames_gt_zero(url: str) -> bool:
    try:
        _, body = _get_json(url)
        return body.get("total_frames", 0) > 0
    except (urllib.error.URLError, ConnectionError):
        return False
