"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/ports.py

Duck-typed interfaces for the acquisition controller, the data source and
the streaming server. The application layer depends only on these; concrete
adapters (real casperfpga/SKARAB or simulated) are selected at the CLI.

Python 2.7 compatible: these are plain base classes with ``NotImplemented``
markers rather than ``typing.Protocol``.

# BINGO Collaboration
# @BINGO-PB
"""


class SkarabController(object):
    """Controls a SKARAB board: load FPG, set initial values, report status."""

    def connect(self):
        raise NotImplementedError

    def load_fpg(self, bitstream, upload=True):
        """Program the board with ``bitstream``, or only read its memory map.

        ``upload=False`` drives the design already loaded on the board (the
        device profile's ``fpg.upload: false``): the bitstream path is still
        used to read the memory map, so the register names resolve.
        """
        raise NotImplementedError

    def set_initial_values(self, **kwargs):
        raise NotImplementedError

    def read_status(self):
        raise NotImplementedError

    def read_properties(self):
        raise NotImplementedError

    def read_bram_frame(self, nchannels):
        """Read one spectrum frame ``(acc_n, spectrum)`` from BRAM registers."""
        raise NotImplementedError

    def start(self):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError


class FrameSource(object):
    """Produces data frames to stream (from the SKARAB/SPEAD receiver)."""

    def open(self, port):
        raise NotImplementedError

    def receive(self, timeout):
        """Return the next raw frame (bytes) or ``None`` on timeout/stop."""
        raise NotImplementedError

    def close(self):
        raise NotImplementedError


class StreamServer(object):
    """Forwards frames to the recording client over UDP."""

    def open(self, target_host, target_port, buffer_size):
        raise NotImplementedError

    def send(self, frame):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError
