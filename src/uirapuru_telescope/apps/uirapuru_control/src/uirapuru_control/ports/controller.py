"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/ports/controller.py

Port for configuring the SKARAB board (the Configurator role in
``skarab_control_flow.md``): load the FPG bitstream and apply register
writes. Concrete adapters (real ``casperfpga`` on the LAN machine, or a
simulated controller) are selected at the composition root (Fase 5/6).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from typing import Protocol

from uirapuru_control.domain.models import SkarabConfig


class SkarabControllerPort(Protocol):
    """Configures the SKARAB from a :class:`SkarabConfig`."""

    def configure(self, config: SkarabConfig) -> bool:
        """Load ``config.fpg`` and write ``config.registers``; return success.

        A ``False`` return means configuration failed (invalid FPG file or a
        register did not respond), which aborts the observation.
        """
        ...
