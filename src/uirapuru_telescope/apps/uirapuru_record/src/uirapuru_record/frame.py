"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/frame.py

Wire format of the data frames streamed by ``uirapuru_acquire``. This mirrors
``uirapuru_acquire.frame`` (the sender defines the protocol) and must be kept
in sync with it.

# BINGO Collaboration
# @BINGO-PB
"""

import struct

import numpy

_MAGIC = b"URPU"
_HEADER = struct.Struct("!4sQdI")
_HEADER_SIZE = _HEADER.size

FRAME_HEADER_SIZE = _HEADER_SIZE


def unpack_frame(payload):
    """Unpack a datagram frame into ``(acc_n, timestamp, spectrum)``."""
    if len(payload) < _HEADER_SIZE:
        raise ValueError("frame payload too short")
    magic, acc_n, timestamp, nch = _HEADER.unpack_from(payload, 0)
    if magic != _MAGIC:
        raise ValueError(f"bad frame magic {magic!r}")
    spectrum = numpy.frombuffer(payload, dtype="<f4", count=nch, offset=_HEADER_SIZE)
    return acc_n, timestamp, spectrum
