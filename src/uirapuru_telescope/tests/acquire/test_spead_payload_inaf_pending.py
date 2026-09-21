"""src/uirapuru_telescope/tests/acquire/test_spead_payload_inaf_pending.py

INAF conformance of the addressed payload item ``0x1800``, against a real capture.

The layout is decided -- two channels of four products per clock cycle -- and the
capture that validates it is ``data/inaf_2026-09-21_20pkts.bin`` (20 datagrams
off the 40GbE: the two packets of one heap, ten times over). What it settled, on
2026-09-21:

1. **byte order ``>u4``**: the auto-correlations come out with no negative value
   at all and the cross products signed around zero, which is what the layout
   predicts of summed squares and of a correlation;
2. **one heap is one full frame**: ``16384`` B = 1024 channels x 4 products x
   4 B, *not* the 512 channels an 8192 B heap would carry;
3. **the product order inside a cycle is ``xx, yy, re_xy, im_xy``**, repeated for
   the second channel -- also shown by the ramp probe (``adc.data_mode: ramp``),
   where the two autos sit ~6 orders of magnitude above the two crosses.

The **frequency order** is settled as well, and this file holds the test that
pins it: the payload is in the raw bin order of the FFT, whose two *band edges*
fold onto each other at the middle of the array (channels 511/512), so the
presentation the controller script builds -- ``fftShift(reversed)`` -- is what
puts a frame on the ascending axis the SDHDF metadata declares. The evidence and
the caveat about the *sign* of that axis are in the module docstring of
``uirapuru_acquire.receiver.payload``.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest

from uirapuru_acquire.receiver.payload import (
    FLAT_PROJECTION,
    PRODUCTS,
    PayloadLayout,
    reorder_frequency,
)
from uirapuru_acquire.receiver.spead_packets import HeapAssembler

CAPTURE_PATH = Path(__file__).parent / "data" / "inaf_2026-09-21_20pkts.bin"

#: One dump of the decimation-8 design: 1024 channels x 4 products x 4 bytes.
FRAME_BYTES = 1024 * 4 * 4


def _datagrams() -> list[bytes]:
    """The captured datagrams, in arrival order."""
    blob = CAPTURE_PATH.read_bytes()
    datagrams: list[bytes] = []
    offset = 0
    while offset < len(blob):
        (size,) = struct.unpack_from(">I", blob, offset)
        offset += 4
        datagrams.append(blob[offset : offset + size])
        offset += size
    return datagrams


def _first_heap_payload() -> bytes:
    """The payload of the first heap in the capture, assembled from its packets."""
    assembler = HeapAssembler()
    for index, datagram in enumerate(_datagrams()):
        assembler.feed(datagram)
        if index >= 1:  # the second packet closes the first heap
            heaps = assembler.take()
            if heaps:
                return heaps[0].payload
    pytest.fail("the capture does not hold a complete heap")


def _heap_payloads() -> list[bytes]:
    """Every heap payload in the capture, in arrival order."""
    assembler = HeapAssembler()
    payloads: list[bytes] = []
    for datagram in _datagrams():
        assembler.feed(datagram)
        payloads.extend(heap.payload for heap in assembler.take())
    return payloads


def test_capture_is_available() -> None:
    """The conformance suite needs the datagrams of at least one heap."""
    datagrams = _datagrams()

    assert len(datagrams) >= 2
    assert {datagram[0] for datagram in datagrams} == {0x53}


def test_one_heap_is_one_full_frame() -> None:
    """Question 2 (settled): a heap carries the whole 1024-channel frame."""
    payload = _first_heap_payload()

    assert len(payload) == FRAME_BYTES
    assert PayloadLayout().n_channels(payload) == 1024


def test_word_endianness_is_big_endian() -> None:
    """Question 1 (settled): ``>u4`` -- the order that yields counts and signs.

    Auto-correlations are sums of squares, so they cannot be negative; the cross
    products are correlations, so they are signed and centre on zero. Only the
    big-endian reading of the captured bytes shows both properties.
    """
    payload = _first_heap_payload()
    parts = PayloadLayout().channels(payload)

    for name in ("xx", "yy"):
        assert (parts[name] < 0).sum() == 0
        assert parts[name].mean() > 0
    # the cross products are signed and small: a correlation, not a sum of
    # squares. ``re_xy`` sits on a constant bias (about -330 counts, see the
    # module docstring of ``payload.py``), so only ``im_xy`` shows both signs.
    # On this capture both crosses run at ~10 % of the autos, hence the 0.2.
    for name in ("re_xy", "im_xy"):
        assert abs(float(parts[name].mean())) < 0.2 * float(parts["xx"].mean())
        assert float(parts[name].std()) < 0.2 * float(parts["xx"].mean())
    assert (parts["im_xy"] > 0).any() and (parts["im_xy"] < 0).any()


def test_word_order_inside_a_channel_matches_the_decided_layout() -> None:
    """The order half of question 3 (settled): ``[xx, yy, re_xy, im_xy]``.

    The four products of one channel arrive in that order and the second channel
    of the cycle repeats it; the two auto-correlations dominate the two cross
    products (in this setup channel 1 is a 50 ohm load, so the cross products
    have nothing to correlate and stay near zero).
    """
    payload = _first_heap_payload()
    parts = PayloadLayout().channels(payload)

    assert list(parts) == list(PRODUCTS)
    # the autos are sums of squares and dominate what is left of the crosses,
    # which on this capture carry the correlator bias (~10 % of the autos).
    autos = min(float(parts["xx"].mean()), float(parts["yy"].mean()))
    crosses = max(abs(float(parts[name].mean())) for name in ("re_xy", "im_xy"))
    assert autos > 5 * crosses


def test_flat_projection_is_not_a_spectrum_in_this_design() -> None:
    """Why the projection has to be named: ``flat`` mixes the four products.

    ``flat`` pads the wire words to 1024 samples, so it holds the first 256
    channels *with their four products interleaved* -- and the third of every
    four words is a *signed* cross product read as an unsigned count, which is
    why the first hardware product looked like a flat line near 2**31 until the
    plan named a product.
    """
    payload = _first_heap_payload()
    layout = PayloadLayout()
    parts = layout.channels(payload)

    flat = layout.spectrum(payload, 1024, FLAT_PROJECTION)
    xx = layout.spectrum(payload, 1024, "xx")

    assert flat.shape == xx.shape == (1024,)
    assert not np.allclose(flat, xx)
    np.testing.assert_allclose(flat[0::4], parts["xx"][:256].astype("f4"))
    np.testing.assert_allclose(flat[1::4], parts["yy"][:256].astype("f4"))
    # the signed cross products, reinterpreted as unsigned counts
    assert flat[2::4].min() > 2**31


def _mean_raw_spectrum() -> np.ndarray:
    """The mean of the capture's heaps, in the raw bin order of the FFT."""
    layout = PayloadLayout(reorder=False)
    payloads = _heap_payloads()

    assert len(payloads) >= 2
    frames = [layout.spectrum(payload, 1024, "xx") for payload in payloads]
    return np.array(frames).mean(axis=0)


def test_the_raw_bin_order_folds_the_band_edges_into_the_middle() -> None:
    """The frequency order (settled 2026-09-21): not in channel order.

    The design runs its DDC over the full 375 MHz, so its two decimation-filter
    transitions have to fall inside the span. In the raw bin order they land on
    top of each other at the middle of the array, while the ends stay at the
    level of the passband -- which is what a readout that is *not* in channel
    order looks like.
    """
    raw = _mean_raw_spectrum()
    band = float(np.median(raw))

    assert raw[480:544].mean() < 0.6 * band
    assert np.r_[raw[:32], raw[-32:]].mean() > 0.9 * band


def test_reorder_frequency_moves_the_fold_to_the_two_ends() -> None:
    """The reorder puts the frame on the ascending axis of the SDHDF metadata.

    Applying ``fftshift(reversed)`` -- the convention of the controller script --
    splits the fold between the two ends (where 932.5 MHz and 1307.5 MHz are) and
    leaves the flat passband in the middle.
    """
    reordered = reorder_frequency(_mean_raw_spectrum())
    band = float(np.median(reordered[448:576]))

    assert reordered[:32].mean() < 0.6 * band
    assert reordered[-32:].mean() < 0.6 * band
