"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/ports/system_telemetry.py

Ports for host system telemetry (Fase 6): a local/remote probe producing
:class:`SystemSample` and a store the dashboard reads. Remote hosts push
samples into the store over the monitor's TCP ``tcp_listen`` channel.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from typing import Protocol

from uirapuru_control.domain.models import SystemSample


class SystemProbePort(Protocol):
    """Samples system metrics (cpu/mem/disk/network) of one host."""

    def sample(self) -> SystemSample:
        """Return the current host system sample."""
        ...


class SystemTelemetryStorePort(Protocol):
    """Holds the latest :class:`SystemSample` per host."""

    def record(self, sample: SystemSample) -> None:
        """Store/update the latest sample for ``sample.host``."""
        ...

    def snapshot(self) -> dict[str, SystemSample]:
        """Return a copy of the latest sample per host."""
        ...
