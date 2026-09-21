"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/ports/sink.py

Port for writing received frames to an SDHDF file (and recording the run in
the telescope catalog when closing).

``SinkResult`` lives here, with the port, not with an adapter: it is what the
caller of ``close()`` gets back, so it belongs to the interface — the CLI
reports it and the tests assert it.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class SinkResult:
    """Outcome of finalizing a recorded observation.

    ``registration_error`` is set when the SDHDF file came out valid but the
    catalog could not be written: the recording is not lost, and the caller has
    to report it instead of pretending the run is traceable.
    """

    frames: int
    valid: bool
    registered: bool = False
    run_id: int | None = None
    registration_error: str | None = None


class SdhdfSinkPort(Protocol):
    """Accumulates frames and finalizes the SDHDF file on close."""

    def add_frame(self, acc_n: int, timestamp: float, spectra: np.ndarray) -> None:
        """Accumulate one integration, with every product the frame carried."""
        ...

    def close(self) -> SinkResult:
        """Write the SDHDF file (auto ``UTC_END``) and register its products."""
        ...
