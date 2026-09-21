"""src/uirapuru_telescope/tests/acquire/test_fake_skarab.py

Simulated SKARAB controller and frame source used in ``--simulate`` mode.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_acquire.frame import unpack_frame
from uirapuru_acquire.skarab.adapters.fake_skarab import FakeFrameSource, FakeSkarabController


def test_controller_lifecycle() -> None:
    controller = FakeSkarabController(nchannels=1024)
    controller.connect()
    controller.load_fpg("INPE_DECIMATION8_1K_FIX.FPG")
    controller.set_initial_values(acc_len=366210)
    assert controller.read_properties()["bitstream"] == "INPE_DECIMATION8_1K_FIX.FPG"
    assert controller.read_properties()["acc_len"] == 366210
    controller.start()
    assert controller.read_status()["running"] is True
    acc_n, spectrum = controller.next_spectrum()
    assert acc_n == 1
    assert spectrum.shape == (1024,)
    controller.stop()
    assert controller.read_status()["running"] is False


def test_fake_frame_source_emits_decodable_frames() -> None:
    controller = FakeSkarabController(nchannels=512)
    controller.start()
    source = FakeFrameSource(controller, rate_hz=1000.0)
    source.open(0)
    frame = source.receive(0.0)
    assert frame is not None
    acc_n, _ts, spectra = unpack_frame(frame)
    assert acc_n >= 1
    assert spectra.shape == (1, 512)
    controller.stop()
