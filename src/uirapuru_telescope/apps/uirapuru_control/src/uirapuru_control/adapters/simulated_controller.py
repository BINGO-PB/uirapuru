"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/simulated_controller.py

Loopback SKARAB controller (Fase 6 E2E): implements
:class:`SkarabControllerPort` without contacting hardware, mirroring
``uirapuru_acquire --simulate``. Configuration succeeds when a hardware profile
is named -- the FPG and the register writes come from that profile's YAML; a
missing profile fails (as loading an absent FPG would on a real board), which
makes the scheduler abort the observation.

The real SKARAB controller (:mod:`uirapuru_control.adapters.field_skarab_controller`,
which drives the field contract on the machine that has ``casperfpga``) is
selected by the composition root when the run is not simulated.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_control.domain.models import SkarabConfig, SkarabOperationResult


class SimulatedSkarabController:
    """Accepts any :class:`SkarabConfig` that names a hardware profile."""

    def __init__(self) -> None:
        self.configured: list[SkarabConfig] = []
        self.operations: list[str] = []

    def acquire(self, config: SkarabConfig) -> SkarabOperationResult:
        """Record the config and report success iff a profile was named.

        The FPG and the register writes live in the device profile YAML, so
        the only thing the plan has to provide is the profile name. Register
        writes are accepted verbatim; the simulated board always acknowledges
        them. Without ``config.profile`` the "FPG load" fails and the
        scheduler aborts -- no acquisition process is started.
        """
        self.configured.append(config)
        self.operations.append("acquire")
        ok = bool(config.profile)
        status = "ok" if ok else "error"
        return SkarabOperationResult(
            action="acquire",
            ok=ok,
            status=status,
            exit_code=0 if ok else 1,
            error=None if ok else "no device profile named: nothing to load",
            report={"script": "simulated", "action": "acquire", "status": status},
        )

    def configure(self, config: SkarabConfig) -> bool:
        """Scheduler-facing shorthand: :meth:`acquire` as a boolean."""
        return self.acquire(config).ok

    def stop(self) -> SkarabOperationResult:
        """Report the simulated end of an operation (always succeeds)."""
        self.operations.append("stop")
        return SkarabOperationResult(
            action="stop",
            ok=True,
            status="ok",
            report={"script": "simulated", "action": "stop", "status": "ok"},
        )

    def stats(self) -> SkarabOperationResult:
        """Report a simulated board identity (always succeeds)."""
        self.operations.append("stats")
        return SkarabOperationResult(
            action="stats",
            ok=True,
            status="ok",
            report={
                "script": "simulated",
                "action": "stats",
                "status": "ok",
                "board": {"host": "simulated", "embedded_software_version": "simulated"},
            },
        )
