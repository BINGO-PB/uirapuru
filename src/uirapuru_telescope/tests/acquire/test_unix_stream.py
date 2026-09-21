"""src/uirapuru_telescope/tests/acquire/test_unix_stream.py

Unix-socket transport roundtrip: the acquisition ``UnixStreamServer``
forwards frames to the recording ``UnixStreamReceiver`` on the same machine.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os

import numpy as np
import pytest

from uirapuru_acquire.frame import pack_frame
from uirapuru_acquire.unix_stream_server import UnixStreamServer
from uirapuru_record.adapters.unix_receiver import UnixStreamReceiver


def test_unix_server_receiver_roundtrip(tmp_path) -> None:
    path = str(tmp_path / "stream.sock")
    receiver = UnixStreamReceiver()
    receiver.open(path, 0, 1 << 20)
    try:
        server = UnixStreamServer()
        server.open(path, 0, 1 << 20)
        try:
            frame = pack_frame(7, 12.5, np.linspace(0.0, 1.0, 512, dtype="<f4"))
            server.send(frame)
            result = receiver.receive_frame(1.0)
        finally:
            server.close()
    finally:
        receiver.close()
    assert result is not None
    acc_n, timestamp, spectra = result
    assert acc_n == 7
    assert timestamp == 12.5
    assert spectra.shape == (1, 512)


def test_unix_receiver_ignores_non_frames(tmp_path) -> None:
    path = str(tmp_path / "noise.sock")
    receiver = UnixStreamReceiver()
    receiver.open(path, 0, 1 << 20)
    try:
        server = UnixStreamServer()
        server.open(path, 0, 1 << 20)
        try:
            server.send(b"not-a-frame")
            assert receiver.receive_frame(0.3) is None
        finally:
            server.close()
    finally:
        receiver.close()


def test_unix_receiver_unlinks_path_on_close(tmp_path) -> None:
    path = str(tmp_path / "cleanup.sock")
    receiver = UnixStreamReceiver()
    receiver.open(path, 0, 1 << 20)
    assert os.path.exists(path)
    receiver.close()
    assert not os.path.exists(path)


def test_unix_server_connect_timeout(tmp_path) -> None:
    server = UnixStreamServer(connect_timeout=0.3)
    path = str(tmp_path / "missing.sock")
    with pytest.raises(OSError):
        server.open(path, 0, 1 << 20)
