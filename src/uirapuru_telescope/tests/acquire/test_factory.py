"""src/uirapuru_telescope/tests/acquire/test_factory.py

The DI composition root: builds the (controller, frame source, stream)
pipeline for every backend (BRAM/SPEAD) and transport (UDP/Unix) pairing.
With ``mode = "spead"`` on real hardware the board streams SPEAD itself, so
the pipeline has no local source and no local stream.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import pytest

from uirapuru_acquire.skarab.adapters.bram_source import BramFrameSource
from uirapuru_acquire.skarab.adapters.casperfpga_adapter import CasperfpgaSkarabController
from uirapuru_acquire.skarab.adapters.fake_skarab import FakeFrameSource, FakeSkarabController
from uirapuru_acquire.skarab.adapters.spead_stream_server import SpeadStreamServer
from uirapuru_acquire.skarab.application.factory import build_pipeline
from uirapuru_acquire.udp_stream_server import UdpStreamServer
from uirapuru_acquire.unix_stream_server import UnixStreamServer


def test_factory_simulate_spead_defaults_emit_spead() -> None:
    controller, source, stream = build_pipeline({"simulate": True, "nchannels": 512})
    assert isinstance(controller, FakeSkarabController)
    assert isinstance(source, FakeFrameSource)
    assert isinstance(stream, SpeadStreamServer)


def test_factory_simulate_bram_unix() -> None:
    controller, source, stream = build_pipeline(
        {"simulate": True, "mode": "bram", "transport": "unix", "nchannels": 512}
    )
    assert isinstance(controller, FakeSkarabController)
    assert isinstance(source, BramFrameSource)
    assert isinstance(stream, UnixStreamServer)


def test_factory_simulate_bram_udp() -> None:
    controller, source, stream = build_pipeline(
        {"simulate": True, "mode": "bram", "transport": "udp", "nchannels": 256}
    )
    assert isinstance(controller, FakeSkarabController)
    assert isinstance(source, BramFrameSource)
    assert isinstance(stream, UdpStreamServer)


def test_factory_real_spead_has_no_local_source_or_stream() -> None:
    controller, source, stream = build_pipeline({"simulate": False, "skarab_host": "10.0.0.3"})
    assert isinstance(controller, CasperfpgaSkarabController)
    assert source is None
    assert stream is None


def test_factory_real_bram_udp() -> None:
    controller, source, stream = build_pipeline(
        {"simulate": False, "mode": "bram", "transport": "udp", "nchannels": 256}
    )
    assert isinstance(controller, CasperfpgaSkarabController)
    assert isinstance(source, BramFrameSource)
    assert isinstance(stream, UdpStreamServer)


def test_factory_simulate_spead_with_urpu_stream() -> None:
    controller, source, stream = build_pipeline(
        {"simulate": True, "mode": "spead", "stream": "urpu", "transport": "unix"}
    )
    assert isinstance(controller, FakeSkarabController)
    assert isinstance(source, FakeFrameSource)
    assert isinstance(stream, UnixStreamServer)


def test_factory_unknown_mode_raises() -> None:
    with pytest.raises(ValueError):
        build_pipeline({"simulate": True, "mode": "unknown"})


def test_factory_unknown_transport_raises() -> None:
    with pytest.raises(ValueError):
        build_pipeline({"simulate": True, "mode": "bram", "transport": "unknown"})


def test_factory_unknown_stream_raises() -> None:
    with pytest.raises(ValueError):
        build_pipeline({"simulate": True, "stream": "unknown"})
