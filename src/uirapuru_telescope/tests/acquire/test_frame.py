"""src/uirapuru_telescope/tests/acquire/test_frame.py

Wire-format frame codec shared between the acquisition controller and the
recording client.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import numpy as np
import pytest

from uirapuru_acquire.frame import FRAME_HEADER_SIZE, pack_frame, unpack_frame
from uirapuru_record.frame import unpack_frame as record_unpack


def test_pack_unpack_roundtrip() -> None:
    spectrum = np.linspace(0.0, 1.0, 1024, dtype="<f4")
    payload = pack_frame(7, 1234.5, spectrum)
    acc_n, timestamp, decoded = unpack_frame(payload)
    assert acc_n == 7
    assert timestamp == pytest.approx(1234.5)
    # a bare spectrum is a one-product frame, and the reader keeps saying how
    # many products arrived instead of leaving it to the caller
    assert decoded.shape == (1, 1024)
    np.testing.assert_allclose(decoded[0], spectrum)


def test_pack_unpack_keeps_every_product_of_a_frame() -> None:
    """One frame is one integration of every product the payload carried.

    The header states the product count, so the reader never has to guess
    whether the values are one spectrum or the four products of the correlator.
    """
    products = np.arange(4 * 8, dtype="<f4").reshape(4, 8)
    payload = pack_frame(3, 12.5, products)
    acc_n, timestamp, decoded = unpack_frame(payload)
    assert acc_n == 3
    assert timestamp == pytest.approx(12.5)
    assert decoded.shape == (4, 8)
    np.testing.assert_allclose(decoded, products)


def test_record_codec_matches_acquire() -> None:
    spectrum = np.full(512, 3.0, dtype="<f4")
    payload = pack_frame(1, 1.0, spectrum)
    acc_n, _ts, decoded = record_unpack(payload)
    assert acc_n == 1
    assert decoded.shape == (1, 512)


def test_unpack_rejects_bad_magic() -> None:
    with pytest.raises(ValueError):
        unpack_frame(b"NOPE" + b"\x00" * 24)


def test_unpack_rejects_a_datagram_shorter_than_the_header() -> None:
    with pytest.raises(ValueError):
        unpack_frame(b"URPU" + b"\x00" * 4)


def test_unpack_rejects_an_empty_shape() -> None:
    """A header claiming no channels (or no products) is not a frame."""
    with pytest.raises(ValueError):
        unpack_frame(pack_frame(1, 1.0, np.zeros(0, dtype="<f4")))


def test_unpack_rejects_a_truncated_payload() -> None:
    """The receivers drop these datagrams instead of half-reading them."""
    payload = pack_frame(1, 1.0, np.zeros(8, dtype="<f4"))
    with pytest.raises(ValueError):
        unpack_frame(payload[:-4])


def test_header_size_constant() -> None:
    assert FRAME_HEADER_SIZE == 28
