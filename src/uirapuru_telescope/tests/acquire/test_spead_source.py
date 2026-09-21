"""src/uirapuru_telescope/tests/acquire/test_spead_source.py

Round trip over the real SPEAD path: the SKARAB-side emitter
(:class:`SpeadStreamServer`) produces INAF heaps and the Python 3 receiver
(:class:`SpeadFrameSource`) decodes them back into ``URPU`` frames.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import socket
import time

import numpy as np
import pytest

from uirapuru_acquire.frame import pack_frame, unpack_frame
from uirapuru_acquire.receiver.payload import (
    FLAT_PROJECTION,
    PRODUCTS,
    reorder_frequency,
)
from uirapuru_acquire.receiver.spead_source import (
    SpeadFrameSource,
    buffer_warning,
    granted_receive_buffer,
)
from uirapuru_acquire.skarab.adapters.spead_stream_server import (
    PAYLOAD_WORD_BYTES,
    TIMESTAMP_SCALE_HZ,
    SpeadStreamServer,
)

pytest.importorskip("spead2")

_NCHANNELS = 8
_SYNC_TIME = 1000
_CHUNK_FRAMES = 2


def _free_udp_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
    finally:
        probe.close()


def _pack(acc_n: int, timestamp: float, spectrum: np.ndarray) -> bytes:
    return pack_frame(acc_n, timestamp, spectrum)


def _drain(source: SpeadFrameSource, expected: int, timeout: float = 5.0) -> list[bytes]:
    frames: list[bytes] = []
    deadline = time.monotonic() + timeout
    while len(frames) < expected and time.monotonic() < deadline:
        frame = source.receive(timeout=0.05)
        if frame is not None:
            frames.append(frame)
    return frames


def test_buffer_warning_explains_a_clamped_receive_buffer() -> None:
    """A small buffer is the difference between "no frames" and a fix."""
    message = buffer_warning(425984, 1 << 26)

    assert message is not None
    assert "425984" in message
    assert "net.core.rmem_max" in message
    assert "sysctl -w net.core.rmem_max=67108864" in message


def test_buffer_warning_is_silent_when_the_buffer_fits_a_heap() -> None:
    assert buffer_warning(1 << 20, 1 << 26) is None
    assert buffer_warning(1 << 26, 1 << 26) is None


def test_granted_receive_buffer_reports_the_kernel_value() -> None:
    """The probe reports what the kernel grants, not what was asked."""
    granted = granted_receive_buffer(1 << 20)

    # the kernel doubles the request at most; the point is that it answered
    assert 0 < granted <= (1 << 21)


def test_decodes_frames_sent_over_spead() -> None:
    port = _free_udp_port()
    # the flat view is the one that carries the payload words unchanged, which
    # is what this round trip is about: the values survive the plumbing. The
    # product axis is asserted by the tests below.
    source = SpeadFrameSource(
        nchannels=_NCHANNELS,
        n_pols=1,
        payload_word_bytes=PAYLOAD_WORD_BYTES,
        payload_products=(FLAT_PROJECTION,),
    )
    source.open(port)
    server = SpeadStreamServer(nchannels=_NCHANNELS, n_pols=1, sync_time=_SYNC_TIME)
    server.open("127.0.0.1", port)
    try:
        spectra = [np.arange(_NCHANNELS, dtype="f4") + index for index in range(3)]
        for index, spectrum in enumerate(spectra):
            server.send(_pack(100 + index, _SYNC_TIME + index, spectrum))
        frames = _drain(source, len(spectra))
        stats = source.stats()
    finally:
        server.close()
        source.close()

    assert len(frames) == len(spectra)
    for index, frame in enumerate(frames):
        acc_n, timestamp, decoded = unpack_frame(frame)
        assert acc_n == 100 + index
        assert timestamp == pytest.approx(_SYNC_TIME + index, abs=0.01)
        np.testing.assert_allclose(decoded[0], spectra[index], rtol=1e-6)
    assert stats.heaps == len(spectra)
    assert stats.frames == len(spectra)
    assert stats.dropped == 0


def test_chunks_frames_in_batches() -> None:
    port = _free_udp_port()
    source = SpeadFrameSource(
        nchannels=_NCHANNELS,
        n_pols=1,
        payload_word_bytes=PAYLOAD_WORD_BYTES,
        chunk_frames=_CHUNK_FRAMES,
    )
    source.open(port)
    server = SpeadStreamServer(nchannels=_NCHANNELS, n_pols=1, sync_time=_SYNC_TIME)
    server.open("127.0.0.1", port)
    try:
        for index in range(5):
            server.send(_pack(index, _SYNC_TIME + index, np.arange(_NCHANNELS, dtype="f4")))
        frames = _drain(source, 5)
        stats = source.stats()
    finally:
        server.close()
        source.close()

    assert len(frames) == 5
    assert stats.chunks >= 3  # 5 frames with chunk_frames == 2
    assert max(stats.chunks, 1) * _CHUNK_FRAMES >= stats.frames


def test_timestamp_scale_comes_from_the_stream() -> None:
    port = _free_udp_port()
    source = SpeadFrameSource(nchannels=_NCHANNELS, n_pols=1, payload_word_bytes=PAYLOAD_WORD_BYTES)
    source.open(port)
    server = SpeadStreamServer(nchannels=_NCHANNELS, n_pols=1, sync_time=_SYNC_TIME)
    server.open("127.0.0.1", port)
    try:
        # one second after the sync epoch == TIMESTAMP_SCALE_HZ ticks
        server.send(_pack(1, _SYNC_TIME + 1.0, np.arange(_NCHANNELS, dtype="f4")))
        frames = _drain(source, 1)
    finally:
        server.close()
        source.close()

    assert len(frames) == 1
    _acc_n, timestamp, _spectrum = unpack_frame(frames[0])
    assert timestamp == pytest.approx(_SYNC_TIME + 1.0, abs=1.0 / TIMESTAMP_SCALE_HZ + 1e-6)


def _round_trip(source: SpeadFrameSource, spectrum: np.ndarray) -> list[bytes]:
    """Send one spectrum with a matching server and return the decoded frames."""
    port = _free_udp_port()
    source.open(port)
    server = SpeadStreamServer(nchannels=_NCHANNELS, n_pols=1, sync_time=_SYNC_TIME)
    server.open("127.0.0.1", port)
    try:
        server.send(_pack(1, _SYNC_TIME, spectrum))
        return _drain(source, 1)
    finally:
        server.close()
        source.close()


def test_receiver_keeps_the_addressed_payload_as_bytes() -> None:
    source = SpeadFrameSource(nchannels=_NCHANNELS, n_pols=1, payload_word_bytes=PAYLOAD_WORD_BYTES)
    frames = _round_trip(source, np.arange(_NCHANNELS, dtype="f4"))
    raw = source.last_payload()
    products = source.last_products()
    stats = source.stats()

    assert len(frames) == 1
    # 0x1800 is the addressed data item: its reassembled bytes are kept whole
    assert raw is not None
    assert len(raw) == PAYLOAD_WORD_BYTES
    assert stats.payload_bytes == PAYLOAD_WORD_BYTES
    # 8192 B = 2048 words = 512 channels of four products
    assert source.layout.dtype.itemsize == 4
    assert source.layout.n_channels(raw) == 512
    # NB: the *fake* emitter still writes a flat pol-major payload, so the
    # words are the spectrum in order -- the decoder is exercised structurally
    # here, not against the real channel/product layout.
    np.testing.assert_allclose(
        np.frombuffer(raw, dtype=source.layout.word_dtype)[:_NCHANNELS].astype("f4"),
        np.arange(_NCHANNELS, dtype="f4"),
    )
    assert products is not None
    assert set(products) == set(source.layout.products)
    assert products["re_xy"].dtype == np.dtype(">i4")
    assert products["xx"].dtype == np.dtype(">u4")


def test_product_projection_feeds_the_urpu_spectrum() -> None:
    source = SpeadFrameSource(
        nchannels=_NCHANNELS,
        n_pols=1,
        payload_word_bytes=PAYLOAD_WORD_BYTES,
        payload_products=("xx",),
    )
    sent = np.array([4, 1, 2, 7, 3, 5, 6, 8], dtype="f4")
    frames = _round_trip(source, sent)

    assert len(frames) == 1
    _acc_n, _timestamp, spectra = unpack_frame(frames[0])
    # The fake emitter writes a flat product-major payload, so "xx" collects the
    # first word of every four-word channel, the band is put in the order of the
    # SDHDF axis (see ``receiver/payload.py``), and the frame is the first
    # ``_NCHANNELS`` of that -- a slice of the ascending band, not of the wire.
    # The flat projection would carry the wire words instead.
    products = source.last_products()
    assert products is not None
    assert spectra.shape == (1, _NCHANNELS)
    np.testing.assert_allclose(spectra[0], reorder_frequency(products["xx"])[:_NCHANNELS])
    assert spectra[0][1] != sent[1]


def test_every_product_of_the_payload_reaches_the_frame() -> None:
    """The default forwards the whole correlation set, not one product of it.

    The four products are one integration, so they travel in one frame, in the
    payload's own product order -- that order is the product axis the SDHDF
    ``data`` array gets (see ``receiver/payload.py``).
    """
    source = SpeadFrameSource(nchannels=_NCHANNELS, n_pols=1, payload_word_bytes=PAYLOAD_WORD_BYTES)
    sent = np.arange(_NCHANNELS, dtype="f4") + 1.0
    frames = _round_trip(source, sent)

    assert len(frames) == 1
    _acc_n, _timestamp, spectra = unpack_frame(frames[0])
    assert spectra.shape == (len(PRODUCTS), _NCHANNELS)

    products = source.last_products()
    assert products is not None
    for index, name in enumerate(PRODUCTS):
        # the fake emitter packs one product per block, so the decoder reads the
        # same band back for every row -- what matters here is the row order
        expected = reorder_frequency(products[name])[:_NCHANNELS]
        np.testing.assert_allclose(spectra[index], expected)


def test_a_flat_session_sends_one_row_of_wire_words() -> None:
    source = SpeadFrameSource(
        nchannels=_NCHANNELS,
        n_pols=1,
        payload_word_bytes=PAYLOAD_WORD_BYTES,
        payload_products=(FLAT_PROJECTION,),
    )

    frames = _round_trip(source, np.arange(_NCHANNELS, dtype="f4"))

    assert len(frames) == 1
    _acc_n, _timestamp, spectra = unpack_frame(frames[0])
    assert spectra.shape == (1, _NCHANNELS)
    raw = source.last_payload()
    assert raw is not None
    words = np.frombuffer(raw, dtype=">u4")[:_NCHANNELS].astype("f4")
    np.testing.assert_allclose(spectra[0], words)
