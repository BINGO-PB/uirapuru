"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/receiver/spead_source.py

Real SPEAD receiver for the INAF / SPEAD-64-48 stream produced by the SKARAB
side. It decodes the raw payload into spectra, keeps its own chunking of the
decoded frames and republishes them as ``URPU`` frames for the downstream
chain (see ``docs/plans/e2e_notebook.md`` section 5.2/5.3).

Three details of the ``spead2`` binding shape this adapter:

- the top bit of an item id marks a 48-bit immediate value, and ``spead2``
  **strips that bit when decoding** (``0x9009`` arrives as ``0x1009``), so the
  local item group declares the *logical* ids for the immediates while the
  payload keeps its wire id ``0x1800``;
- the payload bytes are only reachable through a locally declared item group
  (``ItemGroup.update``), because ``RawItem`` exposes just the id and the
  immediate value. Declaring the map locally also matches the INAF contract:
  the stream carries no descriptors;
- ``0x1800`` is an **addressed data item**: ``spead2`` reassembles its bytes
  from the packet bookkeeping immediates (``0x8003`` payload offset, ``0x8004``
  payload length) while building the heap, and those ids never reach the item
  group (verified on spead2 4.5.0). The reassembled payload is therefore stored
  as **bytes** and only then handed to :class:`~uirapuru_acquire.receiver.
  payload.PayloadLayout`, whose word order, component order and endianness stay
  provisional until a real INAF capture validates them.

This module is part of the Python 3 receiver layer (the SKARAB-side subset
lives in ``uirapuru_acquire.skarab``).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from uirapuru_acquire.frame import pack_frame
from uirapuru_acquire.receiver.payload import (
    DEFAULT_WORD_DTYPE,
    FLAT_PROJECTION,
    ID_PAYLOAD,
    PAYLOAD_WORD_BYTES,
    PayloadLayout,
)

# INAF wire item ids (see docs/plans/e2e_notebook.md section 5.2).
ID_TS_SCALE = 0x9009
ID_CENTRE_FREQ = 0x9011
ID_INT_TIME = 0x9015
ID_SYNC_TIME = 0x9027
ID_CLOCK = 0x9046
ID_TIMESTAMP = 0x9600

#: Bit that marks a 48-bit immediate value in an item id.
IMMEDIATE_BIT = 0x8000

#: Immediates are declared without the immediate bit, as spead2 strips it.
_IMMEDIATE_IDS = (
    ID_TS_SCALE,
    ID_CENTRE_FREQ,
    ID_INT_TIME,
    ID_SYNC_TIME,
    ID_CLOCK,
    ID_TIMESTAMP,
)

_DEFAULT_BUFFER = 1 << 26  # 64 MiB socket receive buffer
_POLL = 0.05


def logical_id(item_id: int) -> int:
    """Return the id ``spead2`` reports for an immediate item."""
    return item_id & ~IMMEDIATE_BIT


@dataclass(frozen=True)
class SpeadStats:
    """Receiver counters (``spead2`` stream statistics plus our own)."""

    heaps: int
    packets: int
    incomplete_heaps: int
    single_packet_heaps: int
    frames: int
    chunks: int
    dropped: int
    #: Bytes of validated payload decoded out of the addressed item ``0x1800``.
    payload_bytes: int = 0


class SpeadFrameSource:
    """Receives the INAF SPEAD stream and yields ``URPU`` frames downstream."""

    def __init__(
        self,
        nchannels: int = 1024,
        n_pols: int = 2,
        payload_dtype: str = DEFAULT_WORD_DTYPE,
        payload_word_bytes: int = PAYLOAD_WORD_BYTES,
        layout: PayloadLayout | None = None,
        payload_projection: str = FLAT_PROJECTION,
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
        self._payload_projection = payload_projection
        self._payload_word_bytes = int(payload_word_bytes)
        self._chunk_frames = max(1, int(chunk_frames))
        self._ring_heaps = int(ring_heaps)
        self._logger = logger
        # the spead2 objects are untyped (no stubs) and only exist while open
        self._spead2: Any = None
        self._thread_pool: Any = None
        self._stream: Any = None
        self._group: Any = None
        self._pending: deque[bytes] = deque()
        self._last_payload: bytes | None = None
        self._heaps = 0
        self._frames = 0
        self._chunks = 0
        self._dropped = 0
        self._payload_bytes = 0
        self._stats: Any = None

    # -- lifecycle ----------------------------------------------------
    def open(self, port: int) -> None:
        """Bind the SPEAD stream to ``port`` and prepare the item map."""
        import spead2
        import spead2.recv

        self._spead2 = spead2
        self._thread_pool = spead2.ThreadPool()
        ring_config = spead2.recv.RingStreamConfig(
            heaps=self._ring_heaps,
            incomplete_keep_payload_ranges=True,
        )
        self._stream = spead2.recv.Stream(
            self._thread_pool, spead2.recv.StreamConfig(), ring_config
        )
        self._stream.add_udp_reader(int(port), buffer_size=_DEFAULT_BUFFER)
        self._group = spead2.ItemGroup()
        self._declare_items(self._group)
        self._stats = self._stream.stats
        if self._logger is not None:
            self._logger.info("receiving SPEAD (INAF 64-48) on port %s", port)

    def _declare_items(self, group: Any) -> None:
        """Declare the INAF item map locally (the stream carries no descriptors).

        ``0x1800`` is declared as an *addressed* item: a ``(payload_word_bytes,)``
        array of unsigned bytes, which is how ``spead2`` reconstructs the bytes
        addressed at offset ``0`` of the heap data area.
        """
        u48 = np.dtype(">u4")
        for item_id in _IMMEDIATE_IDS:
            group.add_item(logical_id(item_id), f"item_{item_id:#06x}", "", (), u48)
        group.add_item(ID_PAYLOAD, "payload", "", (self._payload_word_bytes,), np.dtype(">u1"))

    def close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
        if self._thread_pool is not None:
            self._thread_pool.stop()
        self._stream = None
        self._group = None
        self._thread_pool = None
        self._pending.clear()

    # -- receiving ----------------------------------------------------
    def read_chunk(self, timeout: float = _POLL) -> list[bytes]:
        """Decode up to ``chunk_frames`` heaps and return the packed frames.

        This is the chunking step: the socket/ring buffer is drained in
        batches so the downstream chain is not ping-ponged per datagram.
        """
        if self._stream is None:
            return []
        frames: list[bytes] = []
        deadline = time.monotonic() + max(timeout, 0.0)
        while len(frames) < self._chunk_frames:
            heap = self._next_heap(deadline)
            if heap is None:
                break
            frame = self._decode(heap)
            if frame is not None:
                frames.append(frame)
        if frames:
            self._chunks += 1
        self._pending.extend(frames)
        return frames

    def receive(self, timeout: float = _POLL) -> bytes | None:
        """Return the next ``URPU`` frame, refilling the chunk when empty."""
        if not self._pending:
            self.read_chunk(timeout)
        if not self._pending:
            return None
        return self._pending.popleft()

    def _next_heap(self, deadline: float) -> Any:
        while True:
            try:
                heap = self._stream.get_nowait()
            except self._spead2.Empty:
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.005)
                continue
            self._heaps += 1
            if isinstance(heap, self._spead2.recv.IncompleteHeap):
                self._dropped += 1
                continue
            return heap

    def _decode(self, heap: Any) -> bytes | None:
        """Turn one SPEAD heap into an ``URPU`` frame.

        The bytes of the addressed item ``0x1800`` are stored verbatim first
        (``len(raw)`` is the ``0x8004`` payload length of the heap); decoding
        into a spectrum is a separate, provisional step.
        """
        self._group.update(heap)
        raw = np.asarray(self._group["payload"].value).tobytes()
        self._last_payload = raw
        if len(raw) < self._payload_word_bytes:
            self._dropped += 1
            return None
        self._payload_bytes += len(raw)
        spectrum = self._layout.spectrum(raw, self._nchannels, self._payload_projection)
        timestamp = self._timestamp_seconds()
        self._frames += 1
        return bytes(pack_frame(heap.cnt, timestamp, spectrum))

    def _timestamp_seconds(self) -> float:
        """Rebuild a UNIX timestamp from the INAF immediates."""
        sync_time = float(np.asarray(self._group[f"item_{ID_SYNC_TIME:#06x}"].value))
        ticks = float(np.asarray(self._group[f"item_{ID_TIMESTAMP:#06x}"].value))
        scale = float(np.asarray(self._group[f"item_{ID_TS_SCALE:#06x}"].value)) or 1.0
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

    def stats(self) -> SpeadStats:
        """Snapshot of the receiver counters."""
        raw = self._stats or {}
        return SpeadStats(
            heaps=self._heaps,
            packets=int(raw["packets"]) if "packets" in raw else 0,
            incomplete_heaps=int(raw["incomplete_heaps_evicted"])
            if "incomplete_heaps_evicted" in raw
            else 0,
            single_packet_heaps=int(raw["single_packet_heaps"])
            if "single_packet_heaps" in raw
            else 0,
            frames=self._frames,
            chunks=self._chunks,
            dropped=self._dropped,
            payload_bytes=self._payload_bytes,
        )
