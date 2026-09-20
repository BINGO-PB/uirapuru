"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/ports/launcher.py

Port for spawning and supervising the acquisition-software process (the AS
role): ``uirapuru_record`` / ``uirapuru_orchestrator`` on the same machine or
on a LAN host via SSH (Fase 5). Concrete launchers implement
:class:`ProcessLauncherPort` returning a :class:`LaunchedProcess`.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from typing import Protocol

from uirapuru_control.domain.models import AcquisitionSpec


class LaunchedProcess(Protocol):
    """A handle over a spawned acquisition process."""

    def stop(self, timeout_s: float) -> None:
        """Ask the process to stop gracefully; return within ``timeout_s``."""
        ...

    def kill(self) -> None:
        """Force-kill the process."""
        ...

    def poll(self) -> int | None:
        """Return the exit code, or ``None`` while the process is running."""
        ...


class ProcessLauncherPort(Protocol):
    """Spawns the acquisition software for an :class:`AcquisitionSpec`."""

    def spawn(self, spec: AcquisitionSpec) -> LaunchedProcess:
        """Start the acquisition process and return a handle to it."""
        ...
