"""src/uirapuru_telescope/tests/acquire/test_bram.py

BRAM frame source: polls the controller's BRAM registers and produces
decodable frames (mirroring the PERALEX tutorial).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import numpy as np

from uirapuru_acquire.frame import unpack_frame
from uirapuru_acquire.skarab.adapters.bram_source import BramFrameSource
from uirapuru_acquire.skarab.adapters.fake_skarab import FakeSkarabController


def test_bram_source_emits_decodable_frames() -> None:
    controller = FakeSkarabController(nchannels=512)
    controller.connect()
    source = BramFrameSource(controller, nchannels=512)
    source.open(0)
    frame = source.receive(0.0)
    assert frame is not None
    acc_n, _timestamp, spectra = unpack_frame(frame)
    assert acc_n == 1
    # the BRAM path reads one product: a one-product frame
    assert spectra.shape == (1, 512)
    assert np.all(np.isfinite(spectra))
    source.close()


def test_bram_source_advances_accumulation() -> None:
    controller = FakeSkarabController(nchannels=256)
    controller.connect()
    source = BramFrameSource(controller, nchannels=256)
    source.open(0)
    first = source.receive(0.0)
    second = source.receive(0.0)
    assert first is not None and second is not None
    acc_1, _ts, _s = unpack_frame(first)
    acc_2, _ts, _s = unpack_frame(second)
    assert acc_2 == acc_1 + 1
    source.close()
