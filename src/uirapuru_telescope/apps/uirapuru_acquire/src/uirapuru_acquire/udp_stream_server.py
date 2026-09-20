"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/udp_stream_server.py

UDP streaming server that forwards data frames to the recording client
running in another process on the same machine. The socket send buffer is
sized to absorb bursts.

# BINGO Collaboration
# @BINGO-PB
"""

import socket

from uirapuru_acquire.ports import StreamServer

_DEFAULT_BUFFER = 1 << 24  # 16 MiB send buffer


class UdpStreamServer(StreamServer):
    """Forwards frames to a single UDP destination."""

    def __init__(self, logger=None):
        self._sock = None
        self._target = None
        self._logger = logger

    def open(self, target_host, target_port, buffer_size=_DEFAULT_BUFFER):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, buffer_size)
        # fire-and-forget: unconnected UDP never raises ECONNREFUSED when the
        # recording client is not (yet) listening
        self._target = (target_host, int(target_port))

    def send(self, frame):
        if self._sock is not None and self._target is not None:
            self._sock.sendto(frame, self._target)

    def close(self):
        if self._sock is not None:
            self._sock.close()
            self._sock = None
