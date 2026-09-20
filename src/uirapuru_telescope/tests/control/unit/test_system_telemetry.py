"""src/uirapuru_telescope/tests/control/unit/test_system_telemetry.py

System telemetry (Fase 6-item 1): SystemSample validation, latest-per-host
store semantics and the local Linux probe (guarded to Linux).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
from datetime import datetime

import pytest
from pydantic import ValidationError

from uirapuru_control.application.system_telemetry import SystemTelemetryStore
from uirapuru_control.domain.models import SystemSample

_BASE = datetime(2026, 9, 4, 12, 0, 0)


def _sample(host: str = "skarab_01", **kwargs: object) -> SystemSample:
    return SystemSample(host=host, utc=_BASE, **kwargs)  # type: ignore[arg-type]


def test_store_keeps_latest_sample_per_host() -> None:
    store = SystemTelemetryStore()
    store.record(_sample(host="a", cpu_percent=10.0))
    store.record(_sample(host="b", cpu_percent=50.0))
    store.record(_sample(host="a", cpu_percent=20.0))

    snapshot = store.snapshot()
    assert set(snapshot) == {"a", "b"}
    assert snapshot["a"].cpu_percent == 20.0
    assert snapshot["b"].cpu_percent == 50.0


def test_snapshot_is_a_copy() -> None:
    store = SystemTelemetryStore()
    store.record(_sample(host="a"))
    snapshot = store.snapshot()
    store.clear()
    assert snapshot["a"].host == "a"
    assert store.snapshot() == {}


def test_system_sample_validation() -> None:
    with pytest.raises(ValidationError):
        SystemSample.model_validate({"host": "x", "utc": _BASE, "cpu_percent": 150})
    with pytest.raises(ValidationError):
        SystemSample.model_validate({"utc": _BASE})  # missing host


@pytest.mark.skipif(not os.path.exists("/proc/stat"), reason="Linux /proc required")
def test_linux_probe_samples() -> None:
    from uirapuru_control.adapters.system_probe import LinuxSystemProbe

    probe = LinuxSystemProbe(host="localhost")
    first = probe.sample()
    second = probe.sample()
    assert first.host == "localhost"
    assert first.mem_total_bytes is not None and first.mem_total_bytes > 0
    assert first.disk_total_bytes is not None and first.disk_total_bytes > 0
    assert second.cpu_percent is not None  # delta over two samples
