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
    assert decoded.shape == (1024,)
    np.testing.assert_allclose(decoded, spectrum)


def test_record_codec_matches_acquire() -> None:
    spectrum = np.full(512, 3.0, dtype="<f4")
    payload = pack_frame(1, 1.0, spectrum)
    acc_n, _ts, decoded = record_unpack(payload)
    assert acc_n == 1
    assert decoded.shape == (512,)


def test_unpack_rejects_bad_magic() -> None:
    with pytest.raises(ValueError):
        unpack_frame(b"NOPE" + b"\x00" * 20)


def test_header_size_constant() -> None:
    assert FRAME_HEADER_SIZE == 24
