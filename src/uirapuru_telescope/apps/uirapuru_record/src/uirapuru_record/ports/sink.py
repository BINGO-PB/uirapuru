"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/ports/sink.py

Port for writing received frames to an SDHDF file (and registering the
observation/product when closing).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from typing import Protocol

import numpy as np


class SdhdfSinkPort(Protocol):
    """Accumulates frames and finalizes the SDHDF file on close."""

    def add_frame(self, acc_n: int, timestamp: float, spectrum: np.ndarray) -> None:
        """Accumulate one received frame."""
        ...

    def close(self) -> None:
        """Write the SDHDF file (auto ``UTC_END``) and register products."""
        ...
