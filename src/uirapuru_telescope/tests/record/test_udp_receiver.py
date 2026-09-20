"""src/uirapuru_telescope/tests/record/test_udp_receiver.py

UDP receiver with a large buffer decodes the frames streamed by the
acquisition controller.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import socket

import numpy as np

from uirapuru_acquire.frame import pack_frame
from uirapuru_record.adapters.udp_receiver import UdpStreamReceiver


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_receiver_decodes_frames() -> None:
    port = _free_port()
    receiver = UdpStreamReceiver()
    receiver.open("127.0.0.1", port, 1 << 20)
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            frame = pack_frame(3, 42.0, np.linspace(0.0, 1.0, 512, dtype="<f4"))
            sock.sendto(frame, ("127.0.0.1", port))
        finally:
            sock.close()
        result = receiver.receive_frame(1.0)
    finally:
        receiver.close()
    assert result is not None
    acc_n, timestamp, spectrum = result
    assert acc_n == 3
    assert timestamp == 42.0
    assert spectrum.shape == (512,)
