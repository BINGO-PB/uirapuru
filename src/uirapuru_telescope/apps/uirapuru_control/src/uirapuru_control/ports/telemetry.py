"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/ports/telemetry.py

Port for receiving telemetry from the acquisition process (frames, drops,
link state, errors). A concrete adapter (unix-socket/UDP receiver) lands in
Fase 4; the scheduler (Fase 3) consumes this port so it never touches I/O.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from typing import Protocol

from uirapuru_control.domain.models import TelemetrySample


class TelemetrySourcePort(Protocol):
    """Source of :class:`TelemetrySample` readings from the acquisition."""

    def open(self) -> None:
        """Start receiving telemetry."""
        ...

    def poll(self, timeout_s: float) -> TelemetrySample | None:
        """Return the next sample, or ``None`` on timeout while running."""
        ...

    def close(self) -> None:
        """Stop receiving telemetry and release the channel."""
        ...
