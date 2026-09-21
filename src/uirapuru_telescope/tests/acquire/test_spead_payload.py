"""src/uirapuru_telescope/tests/acquire/test_spead_payload.py

Unit tests of the ``0x1800`` payload layout: the eight words of a clock cycle
are **two channels of four products each** (``XX``, ``YY``, ``Re XY*``,
``Im XY*``), the cross products are re-viewed as signed, and the projection onto
the ``URPU`` spectrum.

These tests only hold the module against itself -- the INAF conformance is not
tested here. ``test_spead_payload_inaf_pending.py`` holds the tests that a real
capture (``.pcap``) will unlock.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import numpy as np
import pytest

from uirapuru_acquire.receiver.payload import (
    ALL_PRODUCTS,
    CHANNELS_PER_CYCLE,
    FLAT_PROJECTION,
    PAYLOAD_WORD_BYTES,
    PRODUCTS,
    SIGNED_PRODUCTS,
    UNSIGNED_PRODUCTS,
    WORDS_PER_CHANNEL,
    WORDS_PER_CYCLE,
    PayloadLayout,
    parse_products,
    reorder_frequency,
    signed_view_dtype,
)

_CYCLES = 3


def _payload(cycles: int = _CYCLES) -> bytes:
    """Return ``cycles`` x 8 big-endian words, 1-based and easy to follow."""
    values = np.arange(1, cycles * WORDS_PER_CYCLE + 1, dtype="u4")
    return values.astype(">u4").tobytes()


def _big_endian(words: np.ndarray) -> np.ndarray:
    return np.asarray(words, dtype="u4").astype(">u4")


def _three_channels() -> bytes:
    """The wire order ``[XX[k], YY[k], Re XY*[k], Im XY*[k], XX[k+1], ...]``."""
    values = np.array(
        [
            10,
            20,
            2**32 - 3,
            2**32 - 7,
            30,
            40,
            50,
            60,
            70,
            80,
            90,
            100,
        ],
        dtype="u4",
    )
    return _big_endian(values).tobytes()


def test_the_layout_is_four_products_of_two_channels_per_cycle() -> None:
    layout = PayloadLayout()

    assert PRODUCTS == ("xx", "yy", "re_xy", "im_xy")
    assert layout.products == PRODUCTS
    assert WORDS_PER_CHANNEL == 4
    assert CHANNELS_PER_CYCLE == 2
    assert WORDS_PER_CYCLE == CHANNELS_PER_CYCLE * WORDS_PER_CHANNEL
    assert UNSIGNED_PRODUCTS == {"xx", "yy"}
    assert SIGNED_PRODUCTS == {"re_xy", "im_xy"}


def test_words_keep_the_raw_bus_view() -> None:
    words = PayloadLayout().words(_payload())

    assert words.shape == (_CYCLES, WORDS_PER_CYCLE)
    assert words.dtype == np.dtype(">u4")
    np.testing.assert_array_equal(words[0], np.arange(1, 9, dtype=">u4"))
    assert int(words[2, 7]) == _CYCLES * WORDS_PER_CYCLE


def test_channels_deinterleave_the_wire_order() -> None:
    parts = PayloadLayout().channels(_three_channels())

    assert set(parts) == set(PRODUCTS)
    assert all(part.shape == (3,) for part in parts.values())
    np.testing.assert_array_equal(parts["xx"], np.array([10, 30, 70], dtype=">u4"))
    np.testing.assert_array_equal(parts["yy"], np.array([20, 40, 80], dtype=">u4"))
    np.testing.assert_array_equal(parts["re_xy"], np.array([-3, 50, 90], dtype=">i4"))
    np.testing.assert_array_equal(parts["im_xy"], np.array([-7, 60, 100], dtype=">i4"))


def test_auto_correlations_stay_unsigned_and_the_cross_products_are_signed() -> None:
    parts = PayloadLayout().channels(_three_channels())

    assert parts["xx"].dtype == np.dtype(">u4")
    assert parts["yy"].dtype == np.dtype(">u4")
    assert parts["re_xy"].dtype == np.dtype(">i4")
    assert parts["im_xy"].dtype == np.dtype(">i4")
    # read unsigned, -3 would be 4294967293; the signed view restores it
    assert int(parts["re_xy"][0]) == -3
    assert int(parts["im_xy"][0]) == -7


def test_n_channels_is_one_per_four_words() -> None:
    layout = PayloadLayout()

    assert layout.n_channels(_payload(cycles=1)) == 2
    assert layout.n_channels(_three_channels()) == 3


def test_a_whole_heap_word_carries_the_expected_number_of_channels() -> None:
    payload = _payload(cycles=PAYLOAD_WORD_BYTES // 4 // WORDS_PER_CYCLE)

    assert len(payload) == PAYLOAD_WORD_BYTES
    assert PayloadLayout().n_channels(payload) == PAYLOAD_WORD_BYTES // 4 // WORDS_PER_CHANNEL
    # 8192 B = 2048 words = 512 channels of four products
    assert PayloadLayout().n_channels(payload) == 512


def test_trailing_partial_channel_is_discarded() -> None:
    payload = _three_channels() + b"\x00\x00\x00\x01"

    assert PayloadLayout().n_channels(payload) == 3
    assert PayloadLayout().channels(payload)["xx"].shape == (3,)


def test_signed_view_dtype_matches_width_and_byte_order() -> None:
    assert signed_view_dtype(np.dtype(">u4")) == np.dtype(">i4")
    assert signed_view_dtype(np.dtype("<u4")) == np.dtype("<i4")
    assert signed_view_dtype(np.dtype("=u4")).itemsize == 4


def test_flat_projection_keeps_the_wire_order() -> None:
    payload = _payload(cycles=PAYLOAD_WORD_BYTES // 4 // WORDS_PER_CYCLE)

    spectrum = PayloadLayout().spectrum(payload, 512, FLAT_PROJECTION)

    assert spectrum.dtype == np.dtype("f4")
    assert spectrum.shape == (512,)
    np.testing.assert_allclose(spectrum[:8], np.arange(1, 9))


def _channel_values(values: list[int]) -> bytes:
    """A payload whose ``xx`` is ``values`` and whose other products are zero."""
    words = np.zeros((len(values), WORDS_PER_CHANNEL), dtype="u4")
    words[:, 0] = values
    return words.astype(">u4").tobytes()


def test_frequency_reorder_is_the_convention_of_the_design() -> None:
    """``fftshift(reversed)``: rotate by half, and nothing else.

    The raw bin order puts the two band edges in the middle of the array (see
    the module docstring of ``payload``); the presentation the collaboration's
    controller script builds moves them to the two ends, which is what makes the
    ascending axis of the SDHDF metadata describe the frame.
    """
    values = np.arange(8)

    np.testing.assert_allclose(reorder_frequency(values), np.fft.fftshift(values[::-1]))
    np.testing.assert_allclose(reorder_frequency(values), [3, 2, 1, 0, 7, 6, 5, 4])


def test_product_projection_reorders_and_the_raw_order_stays_available() -> None:
    payload = _channel_values([0, 1, 2, 3, 4, 5, 6, 7])

    reordered = PayloadLayout().spectrum(payload, 8, "xx")
    raw = PayloadLayout(reorder=False).spectrum(payload, 8, "xx")

    np.testing.assert_allclose(raw, [0, 1, 2, 3, 4, 5, 6, 7])
    np.testing.assert_allclose(reordered, [3, 2, 1, 0, 7, 6, 5, 4])


def test_flat_projection_is_never_reordered() -> None:
    payload = _channel_values([0, 1, 2, 3, 4, 5, 6, 7])

    flat = PayloadLayout().spectrum(payload, 8, FLAT_PROJECTION)

    # the wire view of four products per channel, whatever ``reorder`` says
    np.testing.assert_allclose(flat, [0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])


def test_product_projection_takes_one_product_and_pads() -> None:
    spectrum = PayloadLayout(reorder=False).spectrum(_three_channels(), 4, "xx")

    np.testing.assert_allclose(spectrum, [10.0, 30.0, 70.0, 0.0])


def test_spectrum_rejects_an_unknown_projection() -> None:
    with pytest.raises(ValueError):
        PayloadLayout().spectrum(_payload(), 8, "not_a_product")


def test_spectra_projects_every_product_and_keeps_the_order_asked_for() -> None:
    """The product axis of the SDHDF ``data`` array is built here.

    One row per product, product major, in the order the session asked for: the
    auto-correlations as raw counts, the crosses as signed values, every row on
    the ascending axis of the metadata.
    """
    payload = _three_channels()

    spectra = PayloadLayout().spectra(payload, 3, PRODUCTS)
    reversed_order = PayloadLayout().spectra(payload, 3, tuple(reversed(PRODUCTS)))

    assert spectra.shape == (4, 3)
    np.testing.assert_allclose(spectra[0], reorder_frequency([10, 30, 70]))
    np.testing.assert_allclose(spectra[1], reorder_frequency([20, 40, 80]))
    np.testing.assert_allclose(spectra[2], reorder_frequency([-3, 50, 90]))
    np.testing.assert_allclose(spectra[3], reorder_frequency([-7, 60, 100]))
    np.testing.assert_allclose(reversed_order[0], spectra[3])
    np.testing.assert_allclose(reversed_order[3], spectra[0])


def test_spectra_pads_every_product_to_the_channel_count() -> None:
    spectra = PayloadLayout(reorder=False).spectra(_three_channels(), 4, ("xx", "yy"))

    assert spectra.shape == (2, 4)
    np.testing.assert_allclose(spectra[0], [10.0, 30.0, 70.0, 0.0])
    np.testing.assert_allclose(spectra[1], [20.0, 40.0, 80.0, 0.0])


def test_spectra_flat_is_one_row_of_wire_words() -> None:
    spectra = PayloadLayout().spectra(_payload(cycles=1), WORDS_PER_CYCLE, (FLAT_PROJECTION,))

    assert spectra.shape == (1, WORDS_PER_CYCLE)
    np.testing.assert_allclose(spectra[0], np.arange(1, WORDS_PER_CYCLE + 1))


def test_spectra_rejects_an_unknown_product() -> None:
    with pytest.raises(ValueError):
        PayloadLayout().spectra(_payload(), 8, ("xx", "not_a_product"))


def test_parse_products_accepts_the_selections_a_session_makes() -> None:
    assert parse_products(ALL_PRODUCTS) == PRODUCTS
    assert parse_products("") == PRODUCTS
    assert parse_products("xx") == ("xx",)
    assert parse_products("yy, xx") == ("yy", "xx")
    assert parse_products(FLAT_PROJECTION) == (FLAT_PROJECTION,)


def test_parse_products_refuses_nonsense() -> None:
    with pytest.raises(ValueError):
        parse_products("stokes_v")
    with pytest.raises(ValueError):
        parse_products("flat,xx")
