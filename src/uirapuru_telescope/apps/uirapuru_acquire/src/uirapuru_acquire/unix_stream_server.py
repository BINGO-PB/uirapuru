"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/unix_stream_server.py

Unix-socket streaming server (AF_UNIX datagram) for same-machine streaming to
the recording client — an alternative to the UDP transport.

# BINGO Collaboration
# @BINGO-PB
"""

import socket
import time

from uirapuru_acquire.ports import StreamServer

_DEFAULT_BUFFER = 1 << 24
_CONNECT_TIMEOUT = 10.0
_CONNECT_POLL = 0.05


class UnixStreamServer(StreamServer):
    """Forwards frames to a Unix datagram socket (same machine)."""

    def __init__(self, logger=None, connect_timeout=_CONNECT_TIMEOUT):
        self._sock = None
        self._path = None
        self._logger = logger
        self._connect_timeout = connect_timeout

    def open(self, target_host, target_port, buffer_size=_DEFAULT_BUFFER):
        self._path = str(target_host)  # for the unix transport, host is a path
        if not self._path:
            # connecting to an empty address is EINVAL, not ENOENT: say what the
            # real problem is (the path never reached this process) instead of
            # letting the caller chase an "Invalid argument" from connect()
            raise ValueError(
                "the unix transport needs a socket path, got an empty one "
                "(check [acquisition] unix_socket in the plan)"
            )
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, buffer_size)
        self._connect_with_retry()

    def _connect_with_retry(self):
        """Connect to the receiver, retrying until it binds the socket path."""
        deadline = time.time() + self._connect_timeout
        while True:
            try:
                self._sock.connect(self._path)
                return
            except OSError:
                if time.time() >= deadline:
                    raise
                time.sleep(_CONNECT_POLL)

    def send(self, frame):
        if self._sock is not None:
            self._sock.send(frame)

    def close(self):
        if self._sock is not None:
            self._sock.close()
            self._sock = None
