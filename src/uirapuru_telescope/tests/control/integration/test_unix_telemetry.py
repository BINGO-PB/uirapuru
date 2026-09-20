"""src/uirapuru_telescope/tests/control/integration/test_unix_telemetry.py

Unix telemetry adapter (Fase 4): send -> poll round-trip over an AF_UNIX
datagram socket, timeout behaviour and socket cleanup.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from uirapuru_control.adapters.unix_telemetry import (
    UnixTelemetrySource,
    decode_sample,
    encode_sample,
    send_sample,
)
from uirapuru_control.domain.models import TelemetrySample

_UTC = datetime(2026, 9, 4, 12, 0, 0)


def test_encode_decode_roundtrip() -> None:
    sample = TelemetrySample(utc=_UTC, frames=7, dropped=0, link_ok=True)
    assert decode_sample(encode_sample(sample)) == sample


def test_unix_socket_roundtrip(tmp_path: Path) -> None:
    socket_path = tmp_path / "telemetry.sock"
    source = UnixTelemetrySource(socket_path)
    source.open()
    try:
        sample = TelemetrySample(utc=_UTC, frames=7, link_ok=True)
        send_sample(socket_path, sample)
        received = source.poll(1.0)
        assert received == sample
        # no further datagram -> timeout returns None
        assert source.poll(0.05) is None
    finally:
        source.close()
    assert not socket_path.exists()


def test_poll_before_open_raises(tmp_path: Path) -> None:
    source = UnixTelemetrySource(tmp_path / "not_open.sock")
    try:
        source.poll(0.01)
    except RuntimeError as exc:
        assert "not open" in str(exc)
    else:
        raise AssertionError("expected RuntimeError when polling before open")
