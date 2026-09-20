"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/ports/metrics.py

Ports for the metrics/monitor subsystem (Fase 4): an accumulating store the
scheduler feeds telemetry/lifecycle into, and an HTTP server exposing it as
``GET /status`` / ``GET /health`` for the Dashboard (polling).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from uirapuru_control.domain.models import MetricsSnapshot, TelemetrySample
from uirapuru_control.domain.states import ControlState


class MetricsStorePort(Protocol):
    """Accumulates control lifecycle + telemetry into a snapshot."""

    def reset(self) -> None:
        """Clear accumulated metrics (start of a new observation)."""
        ...

    def set_lifecycle(
        self,
        state: ControlState,
        observation: str | None,
        utc: datetime,
        *,
        error: str | None = None,
    ) -> None:
        """Record the current control lifecycle state."""
        ...

    def record(self, sample: TelemetrySample) -> None:
        """Accumulate one telemetry sample."""
        ...

    def snapshot(self) -> MetricsSnapshot:
        """Return the accumulated snapshot served by the Monitor."""
        ...


class MetricsServerPort(Protocol):
    """HTTP endpoint serving the current :class:`MetricsSnapshot`."""

    def start(self) -> None:
        """Start serving (non-blocking)."""
        ...

    def stop(self) -> None:
        """Stop serving and release the port."""
        ...
