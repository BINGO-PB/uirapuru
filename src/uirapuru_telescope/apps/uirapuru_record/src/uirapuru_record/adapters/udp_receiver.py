"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/adapters/udp_receiver.py

UDP receiver with a large socket buffer that decodes the frames streamed by
the acquisition controller.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import socket

from uirapuru_record.frame import unpack_frame
from uirapuru_record.ports.receiver import Frame

_DEFAULT_BUFFER = 1 << 26  # 64 MiB receive buffer
#: Large enough for the biggest frame the chain can forward (a 4k frame is
#: 28 + 4 products x 4096 channels x 4 B = 65 564 B; a 65 536 B buffer would
#: clip it, and the truncated datagram would be dropped as «not a frame»)
_RECV_SIZE = 1 << 20  # 1 MiB
_TIMEOUT = 0.2


class UdpStreamReceiver:
    """Receives and decodes data frames over UDP."""

    def __init__(self, buffer_size: int = _DEFAULT_BUFFER) -> None:
        self._sock: socket.socket | None = None
        self._buffer_size = buffer_size

    def open(self, host: str, port: int, buffer_size: int) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, buffer_size)
        self._sock.bind((host, int(port)))
        self._sock.settimeout(_TIMEOUT)

    def receive_frame(self, timeout: float) -> Frame | None:
        assert self._sock is not None
        try:
            data, _addr = self._sock.recvfrom(_RECV_SIZE)
        except TimeoutError:
            return None
        try:
            return unpack_frame(data)
        except ValueError:
            return None  # ignore datagrams that are not data frames

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
