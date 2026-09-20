"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/simulated_controller.py

Loopback SKARAB controller (Fase 6 E2E): implements
:class:`SkarabControllerPort` without contacting hardware, mirroring
``uirapuru_acquire --simulate``. Configuration succeeds when a hardware profile
is named -- the FPG and the register writes come from that profile's YAML; a
missing profile fails (as loading an absent FPG would on a real board), which
makes the scheduler abort the observation.

The real SKARAB controller (``casperfpga`` on the py2.7 LAN machine) is wired
in a later hardware phase (Fase 8b); the composition root selects this adapter
for local/loopback runs.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_control.domain.models import SkarabConfig


class SimulatedSkarabController:
    """Accepts any :class:`SkarabConfig` that names a hardware profile."""

    def __init__(self) -> None:
        self.configured: list[SkarabConfig] = []

    def configure(self, config: SkarabConfig) -> bool:
        """Record the config and report success iff a profile was named.

        The FPG and the register writes live in the device profile YAML, so
        the only thing the plan has to provide is the profile name. Register
        writes are accepted verbatim; the simulated board always acknowledges
        them. Without ``config.profile`` the "FPG load" fails and the
        scheduler aborts — no acquisition process is started.
        """
        self.configured.append(config)
        return bool(config.profile)
