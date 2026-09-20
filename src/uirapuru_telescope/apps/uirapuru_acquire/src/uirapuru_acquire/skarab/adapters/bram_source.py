"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/adapters/bram_source.py

BRAM frame source: reads spectra from the SKARAB BRAM registers (poll mode,
mirroring the PERALEX tutorial) instead of receiving SPEAD packets.

# BINGO Collaboration
# @BINGO-PB
"""

import time

from uirapuru_acquire.frame import pack_frame
from uirapuru_acquire.ports import FrameSource


class BramFrameSource(FrameSource):
    """Polls the controller's BRAM registers for the next spectrum."""

    def __init__(self, controller, nchannels=1024):
        self._controller = controller
        self._nchannels = nchannels

    def open(self, port):
        pass

    def receive(self, timeout):
        acc_n, spectrum = self._controller.read_bram_frame(self._nchannels)
        if acc_n is None:
            return None
        return pack_frame(acc_n, time.time(), spectrum)

    def close(self):
        pass
