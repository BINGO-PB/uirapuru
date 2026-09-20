"""src/uirapuru_telescope/tests/acquire/test_spead_payload_inaf_pending.py

INAF conformance of the addressed payload item ``0x1800`` -- pending capture.

The payload layout is decided: each clock cycle carries **two channels of four
products** (``XX``, ``YY``, ``Re XY*``, ``Im XY*``), so ``0x1800`` is a stream
of ``channels x 4 products``. What a short ``.pcap`` -- even a single heap --
must still settle:

1. byte order inside each 32-bit word (``>u4`` vs ``<u4``);
2. how many spectral channels one heap carries: 8192 B = 2048 words = **512
   channels**, which does *not* match ``nchannels = 1024`` of the plan;
3. whether the payload is the raw memory image of ``mem_left_0_*`` -- in which
   case it needs the same ``interleave`` plus ``np.fft.fftshift(samples[::-1])``
   that the controller script applies -- or already arrives in channel order.

Drop the capture at ``tests/acquire/data/inaf_capture.bin`` (raw payload bytes
of the first heap; the layout expected by these tests is documented in
``tests/acquire/data/README.md``) and remove the module-level ``skip`` below.
Every test then fails with the specific question it needs answered, so the
suite can never report a false pass.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from uirapuru_acquire.receiver.payload import PAYLOAD_WORD_BYTES, PayloadLayout

pytestmark = pytest.mark.skip(
    reason="pending a real INAF capture (.pcap): see docs/plans/e2e_notebook.md section 5.2 (P8)"
)

CAPTURE_PATH = Path(__file__).parent / "data" / "inaf_capture.bin"


def _capture_payload() -> bytes:
    """Raw bytes of the addressed item of the first heap in the capture."""
    if not CAPTURE_PATH.is_file():
        pytest.fail(f"missing reference capture: {CAPTURE_PATH}")
    return CAPTURE_PATH.read_bytes()[:PAYLOAD_WORD_BYTES]


def _unresolved(question: str) -> None:
    """Fail with the exact question that the capture plus its reference must answer."""
    pytest.fail(
        f"the capture is in place but this is still unresolved: {question}. "
        "Pin it against the reference decode shipped with the capture "
        "(tests/acquire/data/README.md), then replace this call with the assertion."
    )


def test_capture_is_available() -> None:
    """The conformance suite needs the raw payload bytes of one heap."""
    payload = _capture_payload()

    assert len(payload) == PAYLOAD_WORD_BYTES


def test_word_endianness_matches_the_inaf_capture() -> None:
    """Question 1: ``>u4`` or ``<u4``?

    Decode the same bytes both ways and compare with the values the reference
    decoder of the capture reports for the first channels: only one order can
    produce them.
    """
    payload = _capture_payload()
    big = np.frombuffer(payload, dtype=">u4")
    little = np.frombuffer(payload, dtype="<u4")

    assert big.shape == little.shape
    _unresolved("which word order reproduces the reference channel counts")


def test_word_order_inside_a_channel_matches_the_inaf_capture() -> None:
    """Decided layout, still to confirm against a capture.

    The wire order is ``[XX[k], YY[k], Re XY*[k], Im XY*[k], XX[k+1], ...]``
    (two channels of four products per cycle). The capture must show those four
    products in that order, with ``XX``/``YY`` positive counts and the two cross
    products carrying the two's-complement values the reference reports.
    """
    payload = _capture_payload()
    parts = PayloadLayout().channels(payload)

    assert list(parts) == ["xx", "yy", "re_xy", "im_xy"]
    _unresolved("whether the four products really sit in that order, per channel")


def test_channels_per_heap_matches_the_inaf_capture() -> None:
    """Question 2: how many spectral channels does one 8192 B heap carry?

    ``8192 B`` is 2048 words = **512 channels** of four products, which does
    *not* match ``nchannels = 1024`` of the observation plan. Either the SPEAD
    path carries 512 channels per heap, or one heap holds only part of the
    band -- the reference decode with a known frequency axis settles it.
    """
    payload = _capture_payload()
    layout = PayloadLayout()

    assert layout.n_channels(payload) == 512
    _unresolved("how many channels a heap carries, and how they map to nchannels")


def test_frequency_order_against_the_bram_path() -> None:
    """Question 3: is the payload the raw memory image of ``mem_left_0_*``?

    The controller script interleaves the two blocks and applies
    ``np.fft.fftshift(samples[::-1])``. If the SPEAD payload is the same memory
    image, the decoder owes that interleave and that reversal; if the firmware
    already emits channel order, it owes neither.
    """
    payload = _capture_payload()
    parts = PayloadLayout().channels(payload)

    assert "xx" in parts
    _unresolved("whether the payload needs the BRAM interleave plus fftshift(reverse)")
