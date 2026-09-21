"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/frame.py

Wire format of the data frames streamed by ``uirapuru_acquire``. This mirrors
``uirapuru_acquire.frame`` (the sender defines the protocol) and must be kept
in sync with it.

One frame is one integration: a header (magic, accumulation number, timestamp,
product count, channel count) followed by ``nproducts x nchannels`` float32
values, product major. ``spectra`` therefore always comes back 2-D -- the
payload item ``0x1800`` carries four products per channel, and the SDHDF sink
writes them on the product axis of ``data``.

# BINGO Collaboration
# @BINGO-PB
"""

import struct

import numpy

_MAGIC = b"URPU"
_HEADER = struct.Struct("!4sQdII")
_HEADER_SIZE = _HEADER.size

FRAME_HEADER_SIZE = _HEADER_SIZE


def unpack_frame(payload):
    """Unpack a datagram frame into ``(acc_n, timestamp, spectra)``.

    ``spectra`` is a 2-D array (``nproducts x nchannels``); a frame carrying a
    single spectrum (the BRAM path, or a one-product session) has
    ``spectra.shape[0] == 1``.
    """
    if len(payload) < _HEADER_SIZE:
        raise ValueError("frame payload too short")
    magic, acc_n, timestamp, n_products, n_channels = _HEADER.unpack_from(payload, 0)
    if magic != _MAGIC:
        raise ValueError(f"bad frame magic {magic!r}")
    if n_products < 1 or n_channels < 1:
        raise ValueError(f"bad frame shape {n_products}x{n_channels}")
    spectra = numpy.frombuffer(
        payload, dtype="<f4", count=n_products * n_channels, offset=_HEADER_SIZE
    )
    return acc_n, timestamp, spectra.reshape(n_products, n_channels)
