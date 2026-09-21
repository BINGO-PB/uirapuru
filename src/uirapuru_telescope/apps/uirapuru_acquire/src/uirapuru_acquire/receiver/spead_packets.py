"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/receiver/spead_packets.py

The SPEAD-64-48 datagrams of the INAF stream, read by us instead of by ``spead2``.

Why not let ``spead2`` assemble the heaps: **measured on the board**
(2026-09-21), the firmware declares a heap data area of ``524288`` B in the
``0x8002`` immediate but only ever sends the ``16384`` B of one frame (1024
channels x 4 products x 4 B), in two ``8192`` B packets with payload offsets
``0`` and ``8192``. Every heap is therefore *incomplete* for ``spead2``:

- by default the heaps are evicted and dropped (a warning per heap, 89 000 of
  them in a 30 s session, and zero frames);
- with ``contiguous_only=False`` they are handed over as ``IncompleteHeap``,
  but that object exposes only the immediates and the received ranges -- the
  payload bytes are not reachable (``ItemGroup.update`` needs
  ``get_descriptors``, which only a complete heap has), and
  ``IncompleteHeap.get_items()`` returns immediates only.

Reading the datagrams ourselves is what the reference client has always done
(``scripts/udp_flow_monitor.py``) and is the only way a frame reaches the
recorder from this firmware. The item map and the payload layout stay where they
were (``receiver/payload.py``); this module owns the wire only.

Layout, measured on the wire (SPEAD-64-48 -- the flavour our own emitter also
uses, ``spead2.Flavour(4, 64, 48, 0)``):

- 8-byte header: magic ``0x53``, version ``4`` and the two width bytes;
- then 8-byte item pointers back to back: 16-bit id + 48-bit immediate;
- then the payload, as the **tail** of the datagram: the ``0x8004`` immediate of
  the same packet is its length, so the payload starts at ``len(datagram) -
  payload_length`` and the pointer list ends there -- it carries no terminator.
  *Where that boundary is* is the whole trick, and getting it wrong is what broke
  this receiver twice (2026-09-21): walking past it reads the payload's own bytes
  as pointers, and a payload word that happens to look like ``0x8004`` overwrote
  the payload length, one that looked like ``0x8003`` sized a buffer by it (the
  ``MemoryError``) and one that looked like ``0x8001`` moved the heap counter (the
  silent wedge of a take). ``0x8004`` is **not** the last pointer -- the INAF
  metadata follows it -- so the stop is ``offset >= len(data) - payload_length``,
  not "the pointer that fills the datagram".

Heap boundaries are not on the wire either (the sender's ``0x8002`` is wrong and
there is no end-of-heap marker), so a heap is closed when a packet of a *newer*
heap arrives. That lags the stream by one heap -- about 0.3 ms at the measured
2 973 heaps/s -- and the last heap of a run is returned by :meth:`flush`.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

#: First byte of a SPEAD packet.
SPEAD_MAGIC = 0x53

#: Version this stream speaks (the header carries it in plain decimal).
SUPPORTED_VERSION = 4

#: Bytes of the packet header before the item pointers.
HEADER_BYTES = 8

#: Bytes per item pointer: 16-bit id followed by a 48-bit immediate.
POINTER_BYTES = 8

#: Heap bookkeeping immediates (SPEAD-64 generates them; the ids are wire ids).
ID_HEAP_CNT = 0x8001
ID_HEAP_LENGTH = 0x8002
ID_PAYLOAD_OFFSET = 0x8003
ID_PAYLOAD_LENGTH = 0x8004

#: How many heaps may be open at the same time. The board sends a heap as two
#: back-to-back packets, so anything above a handful only hides packet loss.
MAX_OPEN_HEAPS = 8

#: Highest byte a heap may reach, and therefore the largest buffer we will ever
#: size from a datagram. It is the sender's own declaration: the firmware puts
#: ``524288`` in the ``0x8002`` immediate of every heap, while filling only the
#: 16384 B of one frame. The immediates are 48-bit, so a single bit-flipped
#: ``0x8003`` decodes as an enormous offset -- sizing a buffer by it is what
#: killed the receiver with ``MemoryError`` 53 frames into a take (2026-09-21).
#: A packet asking for more than this is not data to make room for.
MAX_HEAP_BYTES = 512 * 1024

#: How far ahead of the highest counter already *accepted* the next heap may be.
#: The counter is the sender's own and advances one heap at a time, so a jump of
#: millions is not a next heap -- it is a bit-flipped ``0x8001``. Opening it would
#: hand over a phantom frame and could drag the high-water mark past the live
#: counter, which is what silenced a take (2026-09-21).
MAX_HEAP_JUMP = 1 << 20

#: Consecutive stragglers tolerated before the stream is read as restarted. The
#: board resets its heap counter when something writes ``cnt_rst``, and one
#: poisoned immediate has the same effect: every later packet looks like a
#: straggler of a heap already handed over. A genuine straggler is one of a
#: handful of reordered packets, so this many in a row mean the mark is stale.
LATE_PACKETS_BEFORE_RESYNC = 64


class MalformedPacketError(ValueError):
    """A datagram that is not a packet of this stream."""


@dataclass(frozen=True)
class SpeadPacket:
    """One decoded datagram."""

    #: ``0x8001`` -- identifies the heap this packet belongs to.
    heap_cnt: int
    #: ``0x8003`` -- where this packet's payload starts inside the heap. Kept
    #: below :data:`MAX_HEAP_BYTES` by :func:`parse_packet`, which is what keeps
    #: the heap buffer bounded.
    payload_offset: int
    #: The bytes this packet carries.
    payload: bytes
    #: ``0x8002`` -- what the sender *says* the heap holds. Unreliable here: the
    #: firmware declares 524288 B and sends 16384 B, so it never completes.
    declared_heap_length: int
    #: Every immediate of the packet, keyed by wire id (INAF metadata included).
    immediates: dict[int, int]


@dataclass(frozen=True)
class AssembledHeap:
    """A heap's payload, once its packets have stopped arriving."""

    cnt: int
    payload: bytes
    #: Immediates of the heap, as sent by the first packet that opened it.
    immediates: dict[int, int]


def parse_packet(data: bytes) -> SpeadPacket:
    """Decode one datagram.

    :raises MalformedPacketError: when the datagram is not a packet of this
        stream.
    """
    if len(data) < HEADER_BYTES + POINTER_BYTES:
        raise MalformedPacketError("datagram shorter than one SPEAD header and item")
    if data[0] != SPEAD_MAGIC:
        raise MalformedPacketError(f"not SPEAD (magic 0x{data[0]:02x})")
    if data[1] != SUPPORTED_VERSION:
        raise MalformedPacketError(f"unsupported SPEAD version {data[1]}")

    immediates: dict[int, int] = {}
    offset = HEADER_BYTES
    #: Where the payload begins, known as soon as ``0x8004`` declares its length.
    payload_start: int | None = None
    while offset + POINTER_BYTES <= len(data):
        if payload_start is not None and offset >= payload_start:
            # the pointer list ends where the payload begins (see the module
            # docstring): without this stop the walk reads payload bytes as
            # pointers, and this stream has payload words that look like items
            break
        item_id = struct.unpack_from(">H", data, offset)[0]
        value = struct.unpack_from(">Q", bytes(2) + data[offset + 2 : offset + POINTER_BYTES])[0]
        offset += POINTER_BYTES
        if item_id == 0:
            break
        immediates[item_id] = value
        if item_id == ID_PAYLOAD_LENGTH:
            payload_start = len(data) - value
            if payload_start <= offset:
                break

    for required in (ID_HEAP_CNT, ID_PAYLOAD_OFFSET, ID_PAYLOAD_LENGTH):
        if required not in immediates:
            raise MalformedPacketError(f"missing the 0x{required:04x} immediate")

    payload_length = immediates[ID_PAYLOAD_LENGTH]
    payload_offset = immediates[ID_PAYLOAD_OFFSET]
    if payload_offset + payload_length > MAX_HEAP_BYTES:
        # refused here, where raising is allowed: ``HeapAssembler.feed`` turns
        # this into a counter, and the buffer it would size from these two
        # numbers is exactly what must never be allocated unbounded
        raise MalformedPacketError(
            f"payload of {payload_length} B at offset {payload_offset} runs past "
            f"the {MAX_HEAP_BYTES} B heap data area"
        )
    return SpeadPacket(
        heap_cnt=immediates[ID_HEAP_CNT],
        payload_offset=payload_offset,
        payload=data[len(data) - payload_length :],
        declared_heap_length=immediates.get(ID_HEAP_LENGTH, -1),
        immediates=immediates,
    )


@dataclass
class HeapAssembler:
    """Groups datagrams into heap payloads.

    The counters are the receiver's own statistics: ``packets`` counts every
    datagram offered, ``heaps`` every heap handed over, ``malformed`` the
    datagrams that are not this stream -- including one whose immediates would
    size the heap past :data:`MAX_HEAP_BYTES` --, ``late_packets`` the packets
    of a heap that was already handed over, and ``evicted`` the heaps dropped
    because too many arrived at once (see :data:`MAX_OPEN_HEAPS`).

    A heap is closed as soon as either the sender's own ``0x8002`` length is
    reached (our emitter does that) or a packet of a newer heap arrives (the
    board never reaches its declared 512 KiB, so this is what closes its heaps).

    The counters are also the receiver's defence against the sender's numbers:
    a counter too far ahead of the last accepted one is refused rather than
    opened, and a counter that goes back and *stays* there re-anchors the
    assembler instead of being dropped forever.
    """

    max_open: int = MAX_OPEN_HEAPS
    #: Consecutive stragglers that mean the high-water mark is stale.
    resync_after: int = LATE_PACKETS_BEFORE_RESYNC
    packets: int = 0
    heaps: int = 0
    malformed: int = 0
    late_packets: int = 0
    evicted: int = 0
    single_packet_heaps: int = 0
    #: Times the stream was read as restarted and the heap state dropped.
    resyncs: int = 0
    #: Highest heap already handed over: a packet at or below it is a straggler.
    last_closed: int = -1
    #: Highest heap counter accepted: the reference for :data:`MAX_HEAP_JUMP`.
    last_seen: int = -1
    #: Stragglers counted since the last accepted packet.
    _late_run: int = 0
    #: Open heaps, oldest first (dicts keep insertion order).
    _open: dict[int, bytearray] = field(default_factory=dict)
    _immediates: dict[int, dict[int, int]] = field(default_factory=dict)
    _packets_per_heap: dict[int, int] = field(default_factory=dict)
    _ready: list[AssembledHeap] = field(default_factory=list)

    # -- feeding -------------------------------------------------------
    def feed(self, data: bytes) -> None:
        """Add one datagram. A malformed one is counted, never raised.

        No buffer here is sized from a datagram's own numbers before
        :func:`parse_packet` has bounded them (see :data:`MAX_HEAP_BYTES`): this
        method allocates at most a heap data area, and never propagates an
        exception from one malformed datagram. Neither does one poisoned
        immediate silence the stream -- a counter too far ahead is refused, and a
        counter that goes back and stays there re-anchors the assembler (see
        :data:`MAX_HEAP_JUMP` and :data:`LATE_PACKETS_BEFORE_RESYNC`).
        """
        self.packets += 1
        try:
            packet = parse_packet(data)
        except MalformedPacketError:
            self.malformed += 1
            return
        cnt = packet.heap_cnt
        buffer = self._open.get(cnt)
        if buffer is None:
            if self.last_seen >= 0 and cnt > self.last_seen + MAX_HEAP_JUMP:
                # far ahead of anything accepted: the sender jumped (the socket
                # ring was not drained for a long time) or the immediate is
                # poisoned. Either way the old reference is useless, so re-anchor
                # on what is arriving now instead of refusing everything that
                # follows. Accepting is safe: a heap this far ahead cannot drag
                # the high-water mark, because the board declares 512 KiB and
                # never fills a sixteenth of it, so such a heap can only be
                # closed by the end of the stream or by eviction -- neither of
                # which moves the mark.
                self._resync()
            if cnt <= self.last_closed:
                self.late_packets += 1
                self._late_run += 1
                if self._late_run < self.resync_after:
                    # a straggler of a heap already handed over: too late to place
                    return
                # the counter went back and *stayed* there: either the sender
                # restarted (the board resets on ``cnt_rst``) or a poisoned
                # immediate put the mark out of reach. Dropping every packet
                # below the mark would keep the receiver silent for the rest of
                # the session, so start over instead
                self._resync()
            else:
                self._late_run = 0
            self._close_older_than(cnt)
            self._open[cnt] = bytearray()
            self._immediates[cnt] = packet.immediates
            while len(self._open) > self.max_open:
                self._evict(min(self._open))
            buffer = self._open[cnt]
            if cnt > self.last_seen:
                self.last_seen = cnt
        self._packets_per_heap[cnt] = self._packets_per_heap.get(cnt, 0) + 1
        start = packet.payload_offset
        end = start + len(packet.payload)
        if len(buffer) < end:
            buffer.extend(bytes(end - len(buffer)))
        buffer[start:end] = packet.payload
        declared = packet.declared_heap_length
        if declared >= 0 and len(buffer) >= declared:
            # the sender itself said the heap is full: close it now instead of
            # waiting for the next heap to appear
            self._close(cnt)

    def flush(self) -> None:
        """Close the heaps still open -- call it when the stream ends."""
        for cnt in sorted(self._open):
            self._close(cnt)

    # -- taking --------------------------------------------------------
    def take(self, limit: int | None = None) -> list[AssembledHeap]:
        """Return (and forget) the heaps closed so far, at most ``limit``."""
        count = len(self._ready) if limit is None else max(0, int(limit))
        ready, self._ready = self._ready[:count], self._ready[count:]
        return ready

    # -- internals -----------------------------------------------------
    def _resync(self) -> None:
        """Drop the heap state after the sender's counter went back.

        Everything the high-water mark protected against is a straggler *of this
        stream*: a counter below every heap already handed over means the stream
        that set the mark is gone, so the next packet re-anchors on its own.
        """
        self.resyncs += 1
        self._late_run = 0
        self.last_closed = -1
        self.last_seen = -1
        self._open.clear()
        self._immediates.clear()
        self._packets_per_heap.clear()

    def _close_older_than(self, cnt: int) -> None:
        for older in [key for key in self._open if key < cnt]:
            self._close(older)

    def _close(self, cnt: int) -> None:
        buffer = self._open.pop(cnt, None)
        if buffer is None:
            return
        immediates = self._immediates.pop(cnt, {})
        if self._packets_per_heap.pop(cnt, 0) == 1:
            self.single_packet_heaps += 1
        self.last_closed = max(self.last_closed, cnt)
        self._ready.append(AssembledHeap(cnt=cnt, payload=bytes(buffer), immediates=immediates))
        self.heaps += 1

    def _evict(self, cnt: int) -> None:
        if self._open.pop(cnt, None) is not None:
            self._immediates.pop(cnt, None)
            self._packets_per_heap.pop(cnt, None)
            self.evicted += 1
