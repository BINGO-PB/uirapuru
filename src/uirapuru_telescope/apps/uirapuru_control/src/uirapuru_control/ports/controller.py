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

from uirapuru_control.domain.models import SkarabConfig, SkarabOperationResult


class SkarabControllerPort(Protocol):
    """Configures the SKARAB and reports on it (the Configurator role).

    ``acquire``/``stop``/``stats`` are the three operations of the field
    contract, in the vocabulary of the operator; ``configure`` is the narrow
    shorthand the scheduler drives an observation with.
    """

    def acquire(self, config: SkarabConfig) -> SkarabOperationResult:
        """Program and configure the board, then enunciate the stream.

        This is the field script's default action: load the FPG (unless the
        profile says not to), configure the ADCs, sync the counters and write
        the SPEAD destination. It does **not** read data -- the board emits the
        stream and the receiver records it.
        """
        ...

    def configure(self, config: SkarabConfig) -> bool:
        """Configure the board for an observation; return whether it worked.

        A ``False`` return means configuration failed (invalid FPG file or a
        register did not respond), which aborts the observation.
        """
        ...

    def stop(self) -> SkarabOperationResult:
        """End the operation, disabling the ADC data output.

        Never reprograms the board: the design already loaded is the one that
        keeps running.
        """
        ...

    def stats(self) -> SkarabOperationResult:
        """Read the board identity, the network links and the running design.

        Strictly read-only: it never reprograms nor writes a register.
        """
        ...
