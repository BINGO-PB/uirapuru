"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/frame.py

Wire format for data frames streamed from the acquisition controller to the
recording client: a fixed header (magic, accumulation number, timestamp,
channel count) followed by ``nchannels`` float32 spectrum values.

For the software skeleton this stands in for the SPEAD CASPER items; the real
SPEAD parser is an adapter swap on the receiver side. Written in the
Python 2.7 + 3.x common subset.

# BINGO Collaboration
# @BINGO-PB
"""

import struct

import numpy

_MAGIC = b"URPU"
_HEADER = struct.Struct("!4sQdI")
_HEADER_SIZE = _HEADER.size

FRAME_HEADER_SIZE = _HEADER_SIZE


def pack_frame(acc_n, timestamp, spectrum):
    """Pack ``(acc_n, timestamp, spectrum)`` into a UDP datagram frame."""
    data = numpy.asarray(spectrum, dtype="<f4")
    header = _HEADER.pack(_MAGIC, int(acc_n), float(timestamp), data.size)
    return header + data.tobytes()


def unpack_frame(payload):
    """Unpack a datagram frame into ``(acc_n, timestamp, spectrum)``."""
    if len(payload) < _HEADER_SIZE:
        raise ValueError("frame payload too short")
    magic, acc_n, timestamp, nch = _HEADER.unpack_from(payload, 0)
    if magic != _MAGIC:
        raise ValueError("bad frame magic %r" % (magic,))
    spectrum = numpy.frombuffer(payload, dtype="<f4", count=nch, offset=_HEADER_SIZE)
    return acc_n, timestamp, spectrum
