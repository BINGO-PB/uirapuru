"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/application/record.py

The recording flow: receive frames from the acquisition controller's UDP
stream and feed them to an SDHDF sink until stopped (signal or duration),
then finalize the file.

Depends only on ports; the concrete receiver/sink are injected at the CLI.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import time
from threading import Event

from uirapuru_record.ports.receiver import StreamReceiverPort
from uirapuru_record.ports.sink import SdhdfSinkPort, SinkResult

_POLL = 0.05


def record_stream(
    receiver: StreamReceiverPort,
    sink: SdhdfSinkPort,
    *,
    host: str = "127.0.0.1",
    port: int = 9000,
    buffer_size: int = 1 << 26,
    duration: float | None = None,
    stop_event: Event | None = None,
    log=None,
) -> SinkResult:
    """Receive frames and sink them; return the sink's finalization result.

    The result carries the frame count, whether the file validated and whether
    the run reached the catalog — a catalog failure is reported there rather
    than raised, because by then the SDHDF file is already written and a
    recording must not be lost to a database hiccup.
    """
    receiver.open(host, port, buffer_size)
    deadline = time.time() + duration if duration else None
    count = 0
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            if deadline is not None and time.time() >= deadline:
                break
            frame = receiver.receive_frame(_POLL)
            if frame is not None:
                sink.add_frame(*frame)
                count += 1
    finally:
        receiver.close()
        if log is not None:
            log.info("finalizing record (%d frames)", count)
        result = sink.close()
    return result
