"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/frame.py

Wire format for data frames streamed from the acquisition controller to the
recording client: a fixed header (magic, accumulation number, timestamp,
product count, channel count) followed by ``nproducts x nchannels`` float32
values, product major.

One frame is **one integration**, not one product. The payload of the INAF
SPEAD item ``0x1800`` carries four products per channel (``XX``, ``YY``,
``Re XY*``, ``Im XY*``), so a frame that forwards all of them is 2-D:
``spectra[i]`` is the spectrum of product ``i``, in the payload's own product
order (see ``uirapuru_acquire.receiver.payload``). A frame that carries a
single spectrum -- the BRAM path, or a session projecting one product --
states ``nproducts = 1``, and every reader can tell the two apart from the
header alone.

For the software skeleton this stands in for the SPEAD CASPER items; the real
SPEAD parser is an adapter swap on the receiver side. Written in the
Python 2.7 + 3.x common subset.

# BINGO Collaboration
# @BINGO-PB
"""

import struct

import numpy

_MAGIC = b"URPU"
_HEADER = struct.Struct("!4sQdII")
_HEADER_SIZE = _HEADER.size

FRAME_HEADER_SIZE = _HEADER_SIZE


def pack_frame(acc_n, timestamp, spectra):
    """Pack ``(acc_n, timestamp, spectra)`` into a UDP datagram frame.

    ``spectra`` is either one spectrum (1-D, written as a one-product frame) or
    one spectrum per product (2-D, product major). The header states the shape,
    so the reader never has to assume it.
    """
    data = numpy.asarray(spectra, dtype="<f4")
    if data.ndim == 1:
        data = data.reshape(1, -1)
    if data.ndim != 2:
        raise ValueError("spectra must be 1-D or 2-D, got %d dimensions" % data.ndim)
    n_products, n_channels = data.shape
    header = _HEADER.pack(_MAGIC, int(acc_n), float(timestamp),
                          int(n_products), int(n_channels))
    return header + data.tobytes()


def unpack_frame(payload):
    """Unpack a datagram frame into ``(acc_n, timestamp, spectra)``.

    ``spectra`` is always 2-D (``nproducts x nchannels``): a caller that
    forwards a single product indexes ``spectra[0]``.
    """
    if len(payload) < _HEADER_SIZE:
        raise ValueError("frame payload too short")
    magic, acc_n, timestamp, n_products, n_channels = _HEADER.unpack_from(payload, 0)
    if magic != _MAGIC:
        raise ValueError("bad frame magic %r" % (magic,))
    if n_products < 1 or n_channels < 1:
        raise ValueError("bad frame shape %dx%d" % (n_products, n_channels))
    spectra = numpy.frombuffer(payload, dtype="<f4", count=n_products * n_channels,
                               offset=_HEADER_SIZE)
    return acc_n, timestamp, spectra.reshape(n_products, n_channels)
