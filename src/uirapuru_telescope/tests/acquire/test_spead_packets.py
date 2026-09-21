"""src/uirapuru_telescope/tests/acquire/test_spead_packets.py

The wire reader of the INAF SPEAD stream, checked against a real capture.

``inaf_2026-09-21_20pkts.bin`` holds 20 datagrams straight off the 40GbE (the
board ``10.10.20.101:10000`` into ``10.10.20.1:8512``, 2026-09-21), stored as a
``uint32`` big-endian length followed by the datagram. It is the evidence behind
``receiver/spead_packets.py``: the firmware declares a 512 KiB heap in ``0x8002``
and sends 16 KiB per dump, so a receiver cannot wait for the sender to say where
a heap ends -- and ``spead2`` drops exactly those heaps (see the module
docstring of the parser).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from uirapuru_acquire.receiver.spead_packets import (
    ID_HEAP_CNT,
    ID_HEAP_LENGTH,
    ID_PAYLOAD_LENGTH,
    ID_PAYLOAD_OFFSET,
    MAX_HEAP_BYTES,
    MAX_HEAP_JUMP,
    HeapAssembler,
    MalformedPacketError,
    parse_packet,
)

_CAPTURE = Path(__file__).parent / "data" / "inaf_2026-09-21_20pkts.bin"

#: Datagrams whose payload happens to carry bytes that look like item pointers
#: (``0x8004`` among them). Straight off the 40GbE on 2026-09-21: the receiver
#: rejected one datagram in ~60 because of them, and the heap it belonged to was
#: handed over with half its payload.
_CAPTURE_ITEMLIKE = Path(__file__).parent / "data" / "inaf_2026-09-21_itemlike_payload.bin"

#: One dump of the decimation-8 design: 1024 channels x 4 products x 4 bytes.
_FRAME_BYTES = 1024 * 4 * 4

#: What the firmware declares as the heap data area, against what it sends.
_DECLARED_HEAP_BYTES = 524288


def _datagrams(path: Path = _CAPTURE) -> list[bytes]:
    """The captured datagrams of ``path``, in arrival order."""
    blob = path.read_bytes()
    datagrams: list[bytes] = []
    offset = 0
    while offset < len(blob):
        (size,) = struct.unpack_from(">I", blob, offset)
        offset += 4
        datagrams.append(blob[offset : offset + size])
        offset += size
    return datagrams


def test_the_capture_is_the_live_stream() -> None:
    datagrams = _datagrams()

    assert len(datagrams) == 20
    assert {len(datagram) for datagram in datagrams} == {8288}
    assert {datagram[0] for datagram in datagrams} == {0x53}
    assert {datagram[1] for datagram in datagrams} == {4}


def test_a_real_packet_parses() -> None:
    packet = parse_packet(_datagrams()[0])

    assert packet.heap_cnt > 0
    assert packet.payload_offset == 0
    assert len(packet.payload) == 8192
    assert packet.immediates[ID_PAYLOAD_LENGTH] == 8192
    assert packet.declared_heap_length == _DECLARED_HEAP_BYTES
    # the INAF metadata travels in the same datagram
    assert 0x9011 in packet.immediates  # DDC centre frequency
    assert 0x9027 in packet.immediates  # sync time


def test_the_two_packets_of_a_heap_land_at_their_offsets() -> None:
    datagrams = _datagrams()
    first = parse_packet(datagrams[0])
    second = parse_packet(datagrams[1])

    assert first.heap_cnt == second.heap_cnt
    assert (first.payload_offset, second.payload_offset) == (0, 8192)

    assembler = HeapAssembler()
    assembler.feed(datagrams[0])
    assembler.feed(datagrams[1])
    assembler.feed(datagrams[2])  # a newer heap closes the one before it
    (heap,) = assembler.take()

    assert heap.cnt == first.heap_cnt
    assert len(heap.payload) == _FRAME_BYTES
    assert heap.payload[:8192] == first.payload
    assert heap.payload[8192:] == second.payload


def test_one_frame_per_heap_and_one_copy_of_the_metadata() -> None:
    datagrams = _datagrams()
    assembler = HeapAssembler()
    for datagram in datagrams:
        assembler.feed(datagram)

    closed = assembler.take()
    assembler.flush()
    flushed = assembler.take()

    assert {len(heap.payload) for heap in closed} == {_FRAME_BYTES}
    assert {len(heap.payload) for heap in flushed} == {_FRAME_BYTES}
    assert assembler.heaps == len(closed) + len(flushed) == 10
    assert assembler.packets == 20
    assert assembler.malformed == 0
    assert assembler.evicted == 0
    assert assembler.late_packets == 0
    # the board sends two packets per heap, never one
    assert assembler.single_packet_heaps == 0
    # the heap counter is what the frame's accumulator index comes from
    counts = [heap.cnt for heap in [*closed, *flushed]]
    assert counts == sorted(counts)
    assert all(heap.immediates for heap in closed)


def test_a_foreign_datagram_is_counted_and_never_raised() -> None:
    assembler = HeapAssembler()
    assembler.feed(bytes(64))
    assembler.feed(b"\x53\x04" + bytes(6))
    assembler.feed(b"who is this")

    assert assembler.malformed == 3
    assert assembler.heaps == 0
    assert assembler.take() == []

    with pytest.raises(MalformedPacketError):
        parse_packet(b"\x00" * 64)


def test_a_packet_of_a_heap_already_handed_over_is_counted_late() -> None:
    datagrams = _datagrams()
    assembler = HeapAssembler()
    for datagram in datagrams[:4]:  # two complete heaps
        assembler.feed(datagram)
    assembler.take()

    assembler.feed(datagrams[0])

    assert assembler.late_packets == 1
    assert assembler.heaps == 1


def _with_immediate(datagram: bytes, item_id: int, value: int) -> bytes:
    """A copy of ``datagram`` with one 48-bit immediate overwritten."""
    patched = bytearray(datagram)
    offset = 8  # the header, then the item pointers back to back
    while offset + 8 <= len(patched):
        if struct.unpack_from(">H", patched, offset)[0] == item_id:
            patched[offset + 2 : offset + 8] = value.to_bytes(6, "big")
            return bytes(patched)
        offset += 8
    raise AssertionError(f"immediate 0x{item_id:04x} is not in the datagram")


def test_the_heap_data_area_is_what_the_sender_declares() -> None:
    """The bound on a heap buffer is the wire's own number, not a guess."""
    assert MAX_HEAP_BYTES == _DECLARED_HEAP_BYTES


def test_a_bit_flipped_payload_offset_is_dropped_not_allocated() -> None:
    """One corrupted immediate must not become a multi-gigabyte buffer.

    Measured on a take (2026-09-21): a datagram whose ``0x8003`` decoded as a
    huge offset asked ``feed`` for that many bytes and the receiver died of
    ``MemoryError`` 53 frames in; the session restarted and rewrote its own
    product each time. Such a packet is not this stream: count it and carry on.
    """
    corrupt = _with_immediate(_datagrams()[0], ID_PAYLOAD_OFFSET, (1 << 48) - 1)

    with pytest.raises(MalformedPacketError):
        parse_packet(corrupt)

    assembler = HeapAssembler()
    assembler.feed(corrupt)

    assert assembler.malformed == 1
    assert assembler.heaps == 0
    assert assembler.take() == []


def test_a_payload_ending_exactly_at_the_area_is_accepted() -> None:
    """The bound is the last valid byte, not the first invalid one."""
    offset = MAX_HEAP_BYTES - 8192  # a full packet's payload, ending on the bound

    packet = parse_packet(_with_immediate(_datagrams()[0], ID_PAYLOAD_OFFSET, offset))

    assert packet.payload_offset == offset


def test_a_payload_word_that_looks_like_a_pointer_does_not_reach_the_fields() -> None:
    """The defect behind both receiver failures of 2026-09-21.

    ``0x8004`` is **not** the last pointer -- the INAF metadata follows it -- so a
    parser that walks until "the pointer that fills the datagram" keeps reading
    the payload's own bytes as pointers. In these captures a payload word looks
    like ``0x8004`` and the packet was rejected (the heap lost a packet, so its
    frame came out with half the band zeroed); in others one looked like
    ``0x8003`` (a buffer sized by it: ``MemoryError``) or ``0x8001`` (the heap
    counter moved, and the receiver went silent for the rest of the session).
    """
    datagrams = _datagrams(_CAPTURE_ITEMLIKE)

    assert len(datagrams) == 8
    for datagram in datagrams:
        packet = parse_packet(datagram)

        assert packet.payload_offset == 0
        assert len(packet.payload) == 8192
        assert packet.declared_heap_length == _DECLARED_HEAP_BYTES
        # the metadata is intact, and the counter is a counter
        assert packet.immediates[0x9015] == 366210  # acc_len of the plan
        assert 0 < packet.heap_cnt < 1 << 20


def test_a_poisoned_counter_cannot_silence_the_stream() -> None:
    """Even a heap that drags the high-water mark recovers, via the re-anchor.

    A heap far ahead with a small declared length closes at once and moves the
    mark, so every packet that follows looks like a straggler -- the silence that
    cost a take. The re-anchor is what makes it self-healing.
    """
    datagrams = _datagrams()
    assembler = HeapAssembler(resync_after=3)
    for datagram in datagrams[:6]:  # three heaps: the mark is live
        assembler.feed(datagram)
    assert len(assembler.take()) == 2

    poisoned = _with_immediate(
        _with_immediate(datagrams[0], ID_HEAP_CNT, 1 << 40), ID_HEAP_LENGTH, 8192
    )
    assembler.feed(poisoned)
    for datagram in datagrams[6:14]:
        assembler.feed(datagram)

    assert assembler.resyncs >= 1, "the stale mark was re-anchored"
    assert assembler.take(), "the stream hands heaps over again"


def test_a_counter_that_jumps_far_ahead_re_anchors() -> None:
    """A stall in the ring leaves a gap no poisoning could explain.

    Refusing those packets would leave the receiver mute for good after any long
    stall, which is the failure this file exists to prevent.
    """
    datagrams = _datagrams()
    assembler = HeapAssembler()
    for datagram in datagrams[:6]:
        assembler.feed(datagram)
    assembler.take()

    # one jump past what the guard allows, measured from the live reference
    ahead = assembler.last_seen + MAX_HEAP_JUMP + 1
    for index, datagram in enumerate(datagrams[6:]):
        assembler.feed(_with_immediate(datagram, ID_HEAP_CNT, ahead + index // 2))

    assert assembler.malformed == 0, "a legitimate jump is not a malformed datagram"
    assert assembler.resyncs == 1
    assert len(assembler.take()) >= 5


def test_a_counter_that_goes_back_re_anchors_instead_of_dropping_forever() -> None:
    """The board resets its heap counter when something writes ``cnt_rst``.

    Feeding the same datagrams with the counter renumbered from 1 is what the
    receiver sees after that reset: without the re-anchor every one of them is a
    straggler of a heap already handed over, for the rest of the session.
    """
    datagrams = _datagrams()
    assembler = HeapAssembler(resync_after=3)
    for datagram in datagrams[:6]:
        assembler.feed(datagram)
    assembler.take()

    restarted = [
        _with_immediate(datagram, ID_HEAP_CNT, 1 + index // 2)
        for index, datagram in enumerate(datagrams)
    ]
    for datagram in restarted:
        assembler.feed(datagram)

    assert assembler.resyncs == 1
    assert assembler.take(), "the stream hands heaps over again"
