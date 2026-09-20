"""src/uirapuru_telescope/tests/acquire/test_spead_stream_server.py

INAF conformance of :class:`SpeadStreamServer`: the emitted datagram must use
the SPEAD-64-48 header (``0x53040206``) with the automatic heap bookkeeping
immediates (``0x8001``-``0x8004``) and a real ``spead2`` receiver must see the
heap counter and the item map.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import socket
import struct
import time

import numpy as np
import pytest

from uirapuru_acquire.frame import pack_frame
from uirapuru_acquire.skarab.adapters.spead_stream_server import (
    ID_PAYLOAD,
    ID_TIMESTAMP,
    PAYLOAD_WORD_BYTES,
    TIMESTAMP_SCALE_HZ,
    SpeadStreamServer,
)

pytest.importorskip("spead2")
import spead2.recv  # noqa: E402

_INAF_HEADER = 0x53040206
# Full 8-byte header of the INAF capture (magic/flavour + trailing word).
_INAF_HEADER_WORD = 0x530402060000000B
_HEAP_BOOKKEEPING = (0x8001, 0x8002, 0x8003, 0x8004)

_ACC_N = 42
_TIMESTAMP = 1000.0
_SYNC_TIME = 1000
_NCHANNELS = 8


def _bound_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(5.0)
    return sock


def _open_server(port: int, **kwargs: object) -> SpeadStreamServer:
    server = SpeadStreamServer(nchannels=_NCHANNELS, n_pols=1, **kwargs)
    server.open("127.0.0.1", port)
    return server


def _parse_heap_immediates(datagram: bytes) -> dict[int, int]:
    """Parse the leading immediate block of a SPEAD-64-48 packet."""
    found: dict[int, int] = {}
    offset = 8  # SPEAD header is 8 bytes (4-byte magic/flavour + heap counter)
    while offset + 8 <= len(datagram):
        item_id = struct.unpack_from(">H", datagram, offset)[0]
        if item_id not in _HEAP_BOOKKEEPING:
            break
        found[item_id] = int.from_bytes(datagram[offset + 2 : offset + 8], "big")
        offset += 8
    return found


def test_datagram_uses_the_inaf_header() -> None:
    sock = _bound_socket()
    server = _open_server(sock.getsockname()[1])
    try:
        server.send(pack_frame(_ACC_N, _TIMESTAMP, np.arange(_NCHANNELS, dtype="f4")))
        datagram, _ = sock.recvfrom(65535)
    finally:
        server.close()
        sock.close()

    header = struct.unpack_from(">I", datagram, 0)[0]
    assert header == _INAF_HEADER


def test_datagram_carries_the_heap_bookkeeping_immediates() -> None:
    sock = _bound_socket()
    server = _open_server(sock.getsockname()[1])
    try:
        server.send(pack_frame(_ACC_N, _TIMESTAMP, np.arange(_NCHANNELS, dtype="f4")))
        datagram, _ = sock.recvfrom(65535)
    finally:
        server.close()
        sock.close()

    immediates = _parse_heap_immediates(datagram)
    assert set(immediates) == set(_HEAP_BOOKKEEPING), immediates
    assert immediates[0x8001] == _ACC_N  # heap counter == accumulation number
    assert immediates[0x8003] == 0  # first (only) packet of the heap


def _free_udp_port() -> int:
    """Reserve an ephemeral UDP port and release it for ``spead2`` to bind."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
    finally:
        probe.close()


def _wire_id(item: object) -> int:
    """Restore the INAF item id from a decoded SPEAD item.

    In SPEAD-64-48 the top bit of an item id marks the entry as an immediate
    (48-bit value); ``spead2`` strips that bit when decoding, so the INAF id
    (e.g. ``0x9009``) comes back as ``0x1009`` with ``is_immediate=True``.
    """
    return int(item.id) | 0x8000 if item.is_immediate else int(item.id)


def test_receiver_sees_heap_counter_timestamp_and_payload_item() -> None:
    port = _free_udp_port()
    thread_pool = spead2.ThreadPool()
    stream = spead2.recv.Stream(thread_pool, spead2.recv.StreamConfig())
    stream.add_udp_reader(port, buffer_size=1 << 22)

    sync_time = 1000
    timestamp = 1001.0  # one second after the sync epoch
    server = _open_server(port, sync_time=sync_time)
    try:
        server.send(pack_frame(_ACC_N, timestamp, np.arange(_NCHANNELS, dtype="f4")))
        heap = _receive(stream)
    finally:
        server.close()
        stream.stop()
        thread_pool.stop()

    assert heap.cnt == _ACC_N
    items = {_wire_id(item): item for item in heap.get_items()}
    assert ID_PAYLOAD in items
    assert ID_TIMESTAMP in items
    assert items[ID_TIMESTAMP].is_immediate
    assert items[ID_TIMESTAMP].immediate_value == TIMESTAMP_SCALE_HZ
    assert not items[ID_PAYLOAD].is_immediate


def _receive(stream: spead2.recv.Stream) -> object:
    deadline = time.time() + 5.0
    while time.time() < deadline:
        try:
            return stream.get_nowait()
        except spead2.Empty:
            time.sleep(0.02)
    raise AssertionError("no SPEAD heap received")


# The INAF capture, in order: heap counter, heap length, payload offset,
# payload length, then the metadata immediates, then the payload pointer.
_INAF_ITEM_ORDER = (
    0x8001,
    0x8002,
    0x8003,
    0x8004,
    0x9009,
    0x9011,
    0x9015,
    0x9027,
    0x9046,
    0x9600,
    0x1800,
)


def test_packet_layout_matches_the_inaf_item_map() -> None:
    """Whole-packet conformance: ids, order, immediates and payload placement.

    ``spead2`` only inlines 48-bit immediates for dtypes of up to six bytes; a
    64-bit dtype would turn the metadata into pointers and grow the heap.
    """
    sock = _bound_socket()
    server = _open_server(sock.getsockname()[1], sync_time=_SYNC_TIME)
    try:
        server.send(pack_frame(_ACC_N, _SYNC_TIME + 1.0, np.arange(_NCHANNELS, dtype="f4")))
        datagram, _ = sock.recvfrom(65535)
    finally:
        server.close()
        sock.close()

    # the whole 8-byte header is byte-identical to the INAF capture
    assert struct.unpack_from(">Q", datagram, 0)[0] == _INAF_HEADER_WORD

    ids = tuple(
        struct.unpack_from(">H", datagram, 8 + 8 * index)[0]
        for index in range(len(_INAF_ITEM_ORDER))
    )
    assert ids == _INAF_ITEM_ORDER

    values = {
        item_id: int.from_bytes(datagram[10 + 8 * index : 16 + 8 * index], "big")
        for index, item_id in enumerate(_INAF_ITEM_ORDER)
    }
    assert values[0x8001] == _ACC_N  # heap counter == accumulation number
    assert values[0x8002] == PAYLOAD_WORD_BYTES  # only the payload is addressed
    assert values[0x8003] == 0
    assert values[0x8004] == PAYLOAD_WORD_BYTES
    assert values[0x9009] == TIMESTAMP_SCALE_HZ
    assert values[0x9027] == _SYNC_TIME
    assert values[0x9600] == TIMESTAMP_SCALE_HZ  # one second after the sync epoch
    assert values[0x1800] == 0  # payload starts at address zero (INAF capture)

    # header + the 11 immediate entries + the raw payload
    assert len(datagram) == 8 + 8 * len(_INAF_ITEM_ORDER) + PAYLOAD_WORD_BYTES
