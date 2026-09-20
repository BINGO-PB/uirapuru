"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/adapters/unix_receiver.py

Unix-socket receiver (AF_UNIX datagram) for same-machine streaming from the
acquisition controller — an alternative to the UDP transport.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
import socket

from uirapuru_record.frame import unpack_frame
from uirapuru_record.ports.receiver import Frame

_DEFAULT_BUFFER = 1 << 26
_RECV_SIZE = 65536
_TIMEOUT = 0.2


class UnixStreamReceiver:
    """Receives and decodes data frames over a Unix datagram socket."""

    def __init__(self, buffer_size: int = _DEFAULT_BUFFER) -> None:
        self._sock: socket.socket | None = None
        self._path: str | None = None

    def open(self, host: str, port: int, buffer_size: int) -> None:
        self._path = str(host)  # for the unix transport, host is a path
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, buffer_size)
        self._sock.bind(self._path)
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
        if self._path is not None and os.path.exists(self._path):
            os.unlink(self._path)
            self._path = None
