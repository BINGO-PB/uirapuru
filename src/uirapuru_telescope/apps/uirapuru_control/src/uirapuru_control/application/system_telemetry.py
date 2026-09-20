"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/application/system_telemetry.py

In-memory store of the latest :class:`SystemSample` per host (Fase 6),
implementing :class:`SystemTelemetryStorePort`. The dashboard reads it via
``/system``; local probes and remote hosts write to it.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import threading

from uirapuru_control.domain.models import SystemSample


class SystemTelemetryStore:
    """Latest host system telemetry, keyed by host name."""

    def __init__(self) -> None:
        self._samples: dict[str, SystemSample] = {}
        self._lock = threading.Lock()

    def record(self, sample: SystemSample) -> None:
        """Store/update the latest sample for ``sample.host``."""
        with self._lock:
            self._samples[sample.host] = sample

    def snapshot(self) -> dict[str, SystemSample]:
        """Return a copy of the latest sample per host."""
        with self._lock:
            return dict(self._samples)

    def clear(self) -> None:
        """Drop all stored samples."""
        with self._lock:
            self._samples.clear()
