"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/unix_telemetry.py

AF_UNIX datagram telemetry channel implementing :class:`TelemetrySourcePort`.

The acquisition process (or a test client) sends JSON-encoded
``TelemetrySample`` datagrams to a bound socket path; the scheduler polls and
decodes them. Format is versioned through the Pydantic JSON encoding of
``TelemetrySample`` (Fase 4, aligned with the same-machine transport used by
the Uirapuru apps).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import socket
import time
from pathlib import Path

from uirapuru_control.domain.models import TelemetrySample

_MAX_DATAGRAM = 1 << 20


def encode_sample(sample: TelemetrySample) -> bytes:
    """Serialize a sample for the wire (JSON)."""
    return sample.model_dump_json().encode("utf-8")


def decode_sample(raw: bytes) -> TelemetrySample:
    """Parse a wire datagram back into a :class:`TelemetrySample`."""
    return TelemetrySample.model_validate_json(raw)


def send_sample(socket_path: str | Path, sample: TelemetrySample) -> None:
    """Send one telemetry datagram to a bound AF_UNIX socket (client side)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
        sender.sendto(encode_sample(sample), str(socket_path))


class UnixTelemetrySource:
    """Binds an AF_UNIX datagram socket and exposes samples via ``poll``."""

    def __init__(self, socket_path: str | Path) -> None:
        self._path = str(socket_path)
        self._socket: socket.socket | None = None

    def open(self) -> None:
        """Bind the socket path (unlinking any stale socket file first)."""
        path = Path(self._path)
        path.unlink(missing_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.bind(self._path)
        self._socket = sock

    def poll(self, timeout_s: float) -> TelemetrySample | None:
        """Return the next decoded sample, or ``None`` on timeout.

        A signal (e.g. ``SIGTERM`` requesting an ordered stop) interrupting
        the blocking ``recv`` is retried until ``timeout_s`` elapses, so it
        is never misreported as a telemetry fault.
        """
        if self._socket is None:
            raise RuntimeError("telemetry socket is not open")
        deadline = time.monotonic() + timeout_s
        while True:
            remaining = max(0.0, deadline - time.monotonic())
            self._socket.settimeout(remaining)
            try:
                raw = self._socket.recv(_MAX_DATAGRAM)
            except TimeoutError:
                return None
            except InterruptedError:
                continue
            return decode_sample(raw)

    def close(self) -> None:
        """Close the socket and remove the socket file."""
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        Path(self._path).unlink(missing_ok=True)
