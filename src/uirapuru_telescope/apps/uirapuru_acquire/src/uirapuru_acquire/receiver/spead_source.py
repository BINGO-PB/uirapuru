"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/receiver/spead_source.py

Real SPEAD receiver for the INAF / SPEAD-64-48 stream produced by the SKARAB
side. It decodes the raw payload into spectra, keeps its own chunking of the
decoded frames and republishes them as ``URPU`` frames for the downstream
chain (see ``docs/plans/e2e_notebook.md`` section 5.2/5.3).

The datagrams are read by :mod:`~uirapuru_acquire.receiver.spead_packets`, not
by ``spead2``: the firmware declares a 512 KiB heap (``0x8002``) and sends the
16 KiB of one frame, so every heap would be "incomplete" -- and the payload of
an incomplete heap is not reachable through the ``spead2`` API (see that module
for the measurement and the wire layout). The reassembled heap payload is
handed to :class:`~uirapuru_acquire.receiver.payload.PayloadLayout` as bytes;
the layout itself (word order, component order and endianness) stays
provisional until the capture it documents validates them.

The item ids below are the **wire** ids: nothing strips the immediate bit here
(``spead2`` reports ``0x9009`` as ``0x1009``).

This module is part of the Python 3 receiver layer (the SKARAB-side subset
lives in ``uirapuru_acquire.skarab``).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import logging
import socket
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from uirapuru_acquire.frame import pack_frame
from uirapuru_acquire.receiver.payload import (
    DEFAULT_WORD_DTYPE,
    PAYLOAD_WORD_BYTES,
    PRODUCTS,
    PayloadLayout,
)
from uirapuru_acquire.receiver.spead_packets import AssembledHeap, HeapAssembler

# INAF wire item ids (see docs/plans/e2e_notebook.md section 5.2).
ID_TS_SCALE = 0x9009
ID_CENTRE_FREQ = 0x9011
ID_INT_TIME = 0x9015
ID_SYNC_TIME = 0x9027
ID_CLOCK = 0x9046
ID_TIMESTAMP = 0x9600

#: Bit that marks a 48-bit immediate value in an item id (the wire ids below
#: carry it; this parser never strips it).
IMMEDIATE_BIT = 0x8000

_DEFAULT_BUFFER = 1 << 26  # 64 MiB socket receive buffer
#: Below this a burst of heaps no longer fits in the socket: heaps land
#: incomplete and no frame is ever assembled out of them.
_MIN_RECEIVE_BUFFER = 1 << 20
#: Largest datagram accepted (the board sends 8288 B; ``spead2`` uses 9200).
_MAX_DATAGRAM = 9200
_POLL = 0.05


def granted_receive_buffer(requested: int = _DEFAULT_BUFFER) -> int:
    """Return the ``SO_RCVBUF`` the kernel really grants (it clamps silently).

    An unprivileged process never gets more than ``net.core.rmem_max``: asking
    for 64 MiB on a host left at the 208 KiB default yields 416 KiB, which is
    smaller than the payload of a single SPEAD heap (512 KiB), so every heap
    arrives incomplete. The probe runs on a throwaway socket, not on the one
    bound to the stream, and needs no privileges.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, int(requested))
        return int(probe.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF))
    finally:
        probe.close()


def buffer_warning(granted: int, requested: int = _DEFAULT_BUFFER) -> str | None:
    """Explain a clamped receive buffer, or ``None`` when it is big enough."""
    if granted >= _MIN_RECEIVE_BUFFER:
        return None
    message = (
        f"UDP receive buffer is {granted} bytes but {requested} were asked for: "
        "the kernel clamps SO_RCVBUF at net.core.rmem_max, so SPEAD heaps arrive "
        "incomplete and no frame is assembled; on this host run "
        f"`sysctl -w net.core.rmem_max={requested}`"
    )
    return message


def logical_id(item_id: int) -> int:
    """Return the id ``spead2`` reports for an immediate item (0x9009 -> 0x1009)."""
    return item_id & ~IMMEDIATE_BIT


@dataclass(frozen=True)
class SpeadStats:
    """Receiver counters (our own, plus what the datagrams say about the stream)."""

    heaps: int
    packets: int
    #: Heaps that never became a frame: dropped because too many were open at
    #: once (``evicted``) or because they were shorter than a payload word.
    incomplete_heaps: int
    single_packet_heaps: int
    frames: int
    chunks: int
    dropped: int
    #: Bytes of validated payload decoded out of the addressed item ``0x1800``.
    payload_bytes: int = 0
    #: Datagrams that were not this stream, or whose immediates would have sized
    #: the heap past the wire's own data area (``spead_packets.MAX_HEAP_BYTES``).
    #: Non-zero means the stream glitched; it is not by itself a receiver fault.
    malformed: int = 0
    #: Datagrams of a heap already handed over: packet reordering, or the symptom
    #: of a counter that went back (see ``spead_packets.LATE_PACKETS_BEFORE_RESYNC``).
    late_packets: int = 0
    #: Times the stream was read as restarted and the heap state dropped.
    resyncs: int = 0


class SpeadFrameSource:
    """Receives the INAF SPEAD stream and yields ``URPU`` frames downstream."""

    def __init__(
        self,
        nchannels: int = 1024,
        n_pols: int = 2,
        payload_dtype: str = DEFAULT_WORD_DTYPE,
        payload_word_bytes: int = PAYLOAD_WORD_BYTES,
        layout: PayloadLayout | None = None,
        payload_products: Sequence[str] = PRODUCTS,
        chunk_frames: int = 64,
        ring_heaps: int = 1024,
        logger: logging.Logger | None = None,
    ) -> None:
        self._nchannels = int(nchannels)
        self._n_pols = max(1, int(n_pols))
        #: Layout of the addressed payload item (see ``receiver/payload.py``):
        #: four products per channel, with the transport byte order still pending
        #: a ``.pcap``.
        self._layout = layout if layout is not None else PayloadLayout(word_dtype=payload_dtype)
        self._payload_products = tuple(payload_products)
        self._payload_word_bytes = int(payload_word_bytes)
        self._chunk_frames = max(1, int(chunk_frames))
        #: How many heaps may be open at once while their packets arrive; the
        #: board sends a heap as two back-to-back packets.
        self._max_open_heaps = max(1, int(ring_heaps))
        self._logger = logger
        self._socket: socket.socket | None = None
        self._assembler = HeapAssembler(max_open=self._max_open_heaps)
        self._pending: deque[bytes] = deque()
        self._last_payload: bytes | None = None
        self._heaps = 0
        self._frames = 0
        self._chunks = 0
        self._dropped = 0
        self._payload_bytes = 0

    # -- lifecycle ----------------------------------------------------
    def open(self, port: int) -> None:
        """Bind a UDP socket to ``port`` and start assembling heaps."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _DEFAULT_BUFFER)
        # the kernel may have clamped the buffer asked above: say so now, while
        # it is still a configuration problem and not a session with no frames
        warning = buffer_warning(granted_receive_buffer(_DEFAULT_BUFFER))
        if warning is not None and self._logger is not None:
            self._logger.warning(warning)
        sock.bind(("", int(port)))
        self._socket = sock
        if self._logger is not None:
            self._logger.info("receiving SPEAD (INAF 64-48) on port %s", port)

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close()
        self._socket = None
        self._pending.clear()

    # -- receiving ----------------------------------------------------
    def read_chunk(self, timeout: float = _POLL) -> list[bytes]:
        """Decode up to ``chunk_frames`` heaps and return the packed frames.

        This is the chunking step: the datagrams are drained in batches so the
        downstream chain is not ping-ponged per packet. The socket read is what
        closes heaps: a heap is ready when a packet of a newer one arrives.
        """
        if self._socket is None:
            return []
        frames: list[bytes] = []
        deadline = time.monotonic() + max(timeout, 0.0)
        while len(frames) < self._chunk_frames:
            self._receive(deadline)
            heaps = self._assembler.take(self._chunk_frames - len(frames))
            for heap in heaps:
                frame = self._decode(heap)
                if frame is not None:
                    frames.append(frame)
            if time.monotonic() >= deadline:
                break
        if frames:
            self._chunks += 1
        self._pending.extend(frames)
        return frames

    def _receive(self, deadline: float) -> None:
        """Read datagrams from the socket until ``deadline`` and assemble them."""
        sock = self._socket
        if sock is None:
            return
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            sock.settimeout(min(remaining, _POLL))
            try:
                data = sock.recv(_MAX_DATAGRAM)
            except TimeoutError:
                return
            except OSError:
                # a socket error is not worth killing the receiver for: the
                # session reports the frames and the counters either way
                return
            self._assembler.feed(data)

    def receive(self, timeout: float = _POLL) -> bytes | None:
        """Return the next ``URPU`` frame, refilling the chunk when empty."""
        if not self._pending:
            self.read_chunk(timeout)
        if not self._pending:
            return None
        return self._pending.popleft()

    def _decode(self, heap: AssembledHeap) -> bytes | None:
        """Turn one assembled heap into an ``URPU`` frame.

        The payload is the heap's data area as the packets spelled it out -- for
        the board, ``nchannels x 4 products x 4 bytes`` (see the module
        docstring of ``receiver/spead_packets.py``); a heap shorter than one
        payload word has nothing to decode and is counted as dropped.

        The frame carries **every product the session selected** (one row per
        product, in the selection's order), so the recording side does not have
        to choose what to keep: see ``receiver/payload.py``.
        """
        raw = heap.payload
        self._last_payload = raw
        if len(raw) < self._payload_word_bytes:
            self._dropped += 1
            return None
        self._payload_bytes += len(raw)
        spectra = self._layout.spectra(raw, self._nchannels, self._payload_products)
        timestamp = self._timestamp_seconds(heap.immediates)
        self._frames += 1
        self._heaps += 1
        return bytes(pack_frame(heap.cnt, timestamp, spectra))

    def _timestamp_seconds(self, immediates: dict[int, int]) -> float:
        """Rebuild a UNIX timestamp from the INAF immediates of one heap."""
        sync_time = float(immediates.get(ID_SYNC_TIME, 0))
        ticks = float(immediates.get(ID_TIMESTAMP, 0))
        scale = float(immediates.get(ID_TS_SCALE, 0)) or 1.0
        return sync_time + ticks / scale

    # -- introspection ------------------------------------------------
    @property
    def layout(self) -> PayloadLayout:
        """Provisional layout used to decode the addressed payload item."""
        return self._layout

    def last_payload(self) -> bytes | None:
        """Raw bytes of the addressed item ``0x1800`` of the most recent heap.

        Exposed undecoded on purpose: the byte order and the number of channels
        per heap are still pending a real INAF capture (see
        ``receiver/payload.py``).
        """
        return self._last_payload

    def last_products(self) -> dict[str, np.ndarray] | None:
        """Split of the most recent payload into its four products per channel."""
        if self._last_payload is None:
            return None
        return self._layout.channels(self._last_payload)

    def products(self) -> tuple[str, ...]:
        """The product names this receiver forwards, in the frame's own order."""
        return self._payload_products

    def stats(self) -> SpeadStats:
        """Snapshot of the receiver counters."""
        opened = self._assembler
        return SpeadStats(
            heaps=opened.heaps,
            packets=opened.packets,
            incomplete_heaps=opened.evicted + self._dropped,
            single_packet_heaps=opened.single_packet_heaps,
            frames=self._frames,
            chunks=self._chunks,
            dropped=self._dropped,
            payload_bytes=self._payload_bytes,
            malformed=opened.malformed,
            late_packets=opened.late_packets,
            resyncs=opened.resyncs,
        )
