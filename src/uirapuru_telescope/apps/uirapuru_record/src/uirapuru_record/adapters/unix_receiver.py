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
#: A 4k frame is 28 + 4 products x 4096 channels x 4 B = 65 564 B, and a recv
#: buffer of 65 536 B (the UDP maximum) clips it by 28 B -- the truncated
#: datagram then fails ``unpack_frame`` and is dropped as «not a frame», which
#: is how a 4096-channel session recorded 0 frames on 2026-10-08.
_RECV_SIZE = 1 << 20  # 1 MiB
_TIMEOUT = 0.2


class UnixStreamReceiver:
    """Receives and decodes data frames over a Unix datagram socket."""

    def __init__(self, buffer_size: int = _DEFAULT_BUFFER) -> None:
        self._sock: socket.socket | None = None
        self._path: str | None = None

    def open(self, host: str, port: int, buffer_size: int) -> None:
        self._path = str(host)  # for the unix transport, host is a path
        # a stale socket file left by a previous, crashed recorder makes this
        # bind fail with ``EADDRINUSE`` -- and, because the file is never
        # removed, every restart fails the same way. Measured on the 24 h run of
        # 2026-10-09: one OOM death of the recorder turned into an unrecoverable
        # run. The recorder owns this path, so remove any leftover before
        # binding (the analogous cleanup on close is below).
        if os.path.exists(self._path):
            os.unlink(self._path)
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
