"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/ports/receiver.py

Port for receiving data frames from the acquisition controller's stream.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from typing import Protocol

import numpy as np

#: ``(acc_n, timestamp, spectra)``. ``spectra`` is 2-D (``nproducts x
#: nchannels``): the payload item ``0x1800`` carries four products per channel
#: and one frame is one integration of all of them.
Frame = tuple[int, float, np.ndarray]


class StreamReceiverPort(Protocol):
    """Receives UDP frames and decodes them into ``(acc_n, ts, spectra)``."""

    def open(self, host: str, port: int, buffer_size: int) -> None:
        """Bind the receiver socket."""
        ...

    def receive_frame(self, timeout: float) -> Frame | None:
        """Return the next frame, or ``None`` on timeout."""
        ...

    def close(self) -> None:
        """Release the socket."""
        ...
