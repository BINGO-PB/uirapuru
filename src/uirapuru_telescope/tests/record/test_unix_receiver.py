"""src/uirapuru_telescope/tests/record/test_unix_receiver.py

Unix-socket receiver decodes the frames streamed by the acquisition
controller over the ``--transport unix`` path.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import numpy as np

from uirapuru_acquire.frame import pack_frame
from uirapuru_acquire.unix_stream_server import UnixStreamServer
from uirapuru_record.adapters.unix_receiver import UnixStreamReceiver


def test_unix_receiver_decodes_frames(tmp_path) -> None:
    path = str(tmp_path / "stream.sock")
    receiver = UnixStreamReceiver()
    receiver.open(path, 0, 1 << 20)
    try:
        server = UnixStreamServer(connect_timeout=2.0)
        server.open(path, 0, 1 << 20)
        try:
            frame = pack_frame(3, 42.0, np.linspace(0.0, 1.0, 512, dtype="<f4"))
            server.send(frame)
            result = receiver.receive_frame(1.0)
        finally:
            server.close()
    finally:
        receiver.close()
    assert result is not None
    acc_n, timestamp, spectra = result
    assert acc_n == 3
    assert timestamp == 42.0
    assert spectra.shape == (1, 512)
