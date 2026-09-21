"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/receiver/payload.py

Decoding of the raw payload carried by the INAF SPEAD **data item** ``0x1800``.

``0x1800`` is an *addressed* item, not a scalar metadata item: its 48-bit slot
holds the address/offset inside the heap data area where its data starts
(``0`` in the INAF capture, i.e. the payload begins at the start of the data
area). The bytes themselves are reassembled from the heap bookkeeping
immediates -- ``0x8002`` heap length, ``0x8003`` payload offset, ``0x8004``
payload length -- which the SPEAD-64-48 flavour generates automatically. Those
four ids are consumed by ``spead2`` while it assembles the heap (verified with
spead2 4.5.0: ``Heap.get_items()`` returns only the metadata immediates plus the
payload item, never ``0x0001``-``0x0004``), so a receiver that declares
``0x1800`` as an addressed item of ``(payload_word_bytes,)`` unsigned bytes
reads the already reassembled payload back from its local item group.

Payload layout (decided, 2026-09-20)
-----------------------------------
Each clock cycle the FPGA bus carries **eight 32-bit words: two consecutive
channels, four products each**::

    word 0: XX[k]         word 4: XX[k+1]
    word 1: YY[k]         word 5: YY[k+1]
    word 2: Re XY*[k]     word 6: Re XY*[k+1]
    word 3: Im XY*[k]     word 7: Im XY*[k+1]

so the payload is a stream of ``channels x 4 products`` in the order
:data:`PRODUCTS` -- ``[XX[k], YY[k], Re XY*[k], Im XY*[k], XX[k+1], ...]``.
``XX``/``YY`` are auto-correlations (raw unsigned counts, ``bin_pt = 0``); the
two cross products are signed, so those words are re-viewed as two's
complement while the transport itself stays unsigned. This also explains the
eight ``vacc_barrel_*`` accumulators of the SYSGEN model (the model and the
original controller script are no longer versioned here).

Confirmed on the wire (2026-09-21, `first_run_dec8_1k` on the real board)
-------------------------------------------------------------------------
A capture of the live stream (`tests/acquire/data/inaf_2026-09-21_20pkts.bin`,
two packets per heap) plus a **ramp probe** (`adc.data_mode: ramp`) settled:

1. **byte order is ``>u4``**: decoding the capture as ``>u4`` gives ``XX``/``YY``
   counts with no negative value at all and cross products signed around zero --
   the properties of the layout above;
2. **one heap is one full frame**: 2 packets of 8192 B = **16384 B = 1024
   channels x 4 products x 4 B**, i.e. ``nchannels = 1024`` of the plan, with
   two channels per 8-word cycle (``CHANNELS_PER_CYCLE``);
3. **the product order inside a cycle is the one above**: the ramp probe shows
   ``[auto, auto, cross, cross]`` repeating for the second channel, and the
   autos are ~6 orders of magnitude above the crosses.

What the products mean is *hardware*, not format: in the first_run setup ADC
channel 0 is a polarisation and channel 1 is a 50 ohm load, which is why ``YY``
reproduces the shape of ``XX`` (same receiver bandpass, including the fold of the
two band-edge transitions at channel 511) at a ratio of ~1.09 -- the load is the
useful reference, and
``re_xy``/``im_xy`` are ~0 by construction (a signal correlated with a load).
Note ``re_xy`` carries a constant offset of ~-330 counts: a correlator bias, not
noise.

Frequency order (decided 2026-09-21, from the sky itself)
--------------------------------------------------------
The payload is **not** in channel order: it is the raw bin order of the FFT,
and that order puts the two *band edges* in the middle of the array. The design
runs the DDC over its full 375 MHz (``resampler 0``), so its two
decimation-filter transitions have to land inside the span; the only in-band
instrumental feature is a wide, flat-bottomed depression centred on channel 511
-- 128 channels (47 MHz) at 52 % of the band's median in the 2 h sky product,
108 channels below 75 % with the bottom at 29 % in the ramp capture. That is two
~20 MHz transitions folded back to back at the +/-Nyquist pair, not a LO notch.
The ends of the array are the flattest, brightest part (the DDC centre,
1120 MHz), and no analogue band edge shows anywhere in the span::

    wire order:  index 0         1120 MHz           (LO, DDC centre)
                 index 511 / 512 1307.5 / 932.5 MHz  (band edges, folded)
                 index 1023      1120 MHz

The collaboration's controller script presents the band as
``np.fft.fftshift(samples[::-1])`` -- the *software* half of a convention whose
*hardware* half is the ``fft_shift`` register (``0x800f5074``, written as
``1023`` by the device profile and by the script alike).
:func:`reorder_frequency` is that step, and :meth:`PayloadLayout.spectrum`
applies it to every product projection, so a decoded frame sits on the ascending
axis the SDHDF metadata declares (932.683 -> 1307.317 MHz). Two caveats:

1. the **sign** of the axis is a convention, not yet a measurement: the fold
   cannot fix it (reversing the array moves it by one bin, which is what the
   ``1023`` register value is for). Confirming it needs a signal of known
   frequency -- a CW tone, or the GNSS/DME allocations around 1164--1240 MHz;
2. :data:`FLAT_PROJECTION` is never reordered: it is the raw wire view for
   diagnostics, and taking it as a spectrum mixes the four products (the third
   block holds signed cross products read as unsigned counts).

The 2 h sky product also settled the redundancy question: its narrow lines have
no mirror twin (1024-i and 1023-i stay at +0.1..1.9 sigma while the lines reach
+9 sigma, and the global asymmetry is 3.4 % against 0.3 % for the ramp), so the
two halves are independent frequencies -- no real-FFT duplication to hide behind,
and the direction is decidable with an absolute frequency reference.

What is asserted where: the layout and the reorder by
``tests/acquire/test_spead_payload.py``, the wire facts by
``tests/acquire/test_spead_packets.py``, and the frequency order against the
capture by ``tests/acquire/test_spead_payload_inaf_pending.py``.

All four products are recorded (2026-09-21)
-------------------------------------------
The four products are one *integration* of one channel set, not four
observations: the recorder writes them on the product axis of the SDHDF ``data``
array (dimension 1, ``PRODUCT_TYPE``), so the file keeps the cross products the
earlier sessions threw away. :meth:`PayloadLayout.spectra` is the projection
that produces that axis, and :func:`parse_products` parses the session's
selection (``all``, ``flat``, or a comma-separated subset of
:data:`PRODUCTS`, in the order given).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

#: Addressed SPEAD item carrying the raw payload (the heap's data item).
ID_PAYLOAD = 0x1800

#: Bytes of payload per heap word (INAF capture: 8192 B = 2048 words).
PAYLOAD_WORD_BYTES = 8192

#: ``bus_create`` input width: eight 32-bit words per clock cycle (32 bytes).
WORDS_PER_CYCLE = 8

#: The four products of one channel, in wire order; the group repeats for the
#: next channel: ``[XX[k], YY[k], Re XY*[k], Im XY*[k], XX[k+1], ...]``.
PRODUCTS: tuple[str, ...] = ("xx", "yy", "re_xy", "im_xy")

#: Words of one channel (its four products).
WORDS_PER_CHANNEL = len(PRODUCTS)

#: Channels that advance per clock cycle (the bus carries two of them).
CHANNELS_PER_CYCLE = WORDS_PER_CYCLE // WORDS_PER_CHANNEL

#: Auto-correlations: raw unsigned counts (``Reinterpret`` + ``bin_pt = 0``).
UNSIGNED_PRODUCTS: frozenset[str] = frozenset({"xx", "yy"})

#: Cross-correlations: signed products, so the same 32 bits are read as two's
#: complement while the transport stays unsigned.
SIGNED_PRODUCTS: frozenset[str] = frozenset({"re_xy", "im_xy"})

#: Transport dtype of the payload words (byte order still pending a ``.pcap``).
DEFAULT_WORD_DTYPE = ">u4"

#: Projection that keeps the flat word order of the payload.
FLAT_PROJECTION = "flat"

#: Selection meaning "every product the payload carries".
ALL_PRODUCTS = "all"

PayloadInput = bytes | bytearray | memoryview | np.ndarray


def signed_view_dtype(word_dtype: np.dtype) -> np.dtype:
    """Return the two's-complement dtype of the same width and byte order."""
    return np.dtype(f"i{word_dtype.itemsize}").newbyteorder(word_dtype.byteorder)


def reorder_frequency(spectrum: np.ndarray) -> np.ndarray:
    """Return ``spectrum`` on the ascending axis the SDHDF metadata declares.

    The raw bin order of this design folds the two band edges into the middle of
    the array (see the module docstring), and the collaboration presents the band
    as ``np.fft.fftshift(samples[::-1])`` -- the same expression the controller
    script applies to the readout BRAMs. This function is that step, and nothing
    else: it permutes, it does not scale or filter.
    """
    return np.fft.fftshift(np.asarray(spectrum)[::-1])


def as_bytes(payload: PayloadInput) -> bytes:
    """Return ``payload`` as plain ``bytes`` without an extra copy when possible."""
    if isinstance(payload, np.ndarray):
        return payload.tobytes()
    return bytes(payload)


def parse_products(text: str) -> tuple[str, ...]:
    """Parse a product selection into the names to project, in the given order.

    ``"all"`` (or an empty string) selects every product the payload carries,
    :data:`FLAT_PROJECTION` selects the raw wire words, and anything else is a
    comma-separated list of product names. The order is preserved: it is the
    order the products will have on the product axis of the recorded product.
    """
    value = text.strip()
    if value in ("", ALL_PRODUCTS):
        return PRODUCTS
    products = tuple(part.strip() for part in value.split(",") if part.strip())
    if not products:
        return PRODUCTS
    if FLAT_PROJECTION in products:
        if products != (FLAT_PROJECTION,):
            raise ValueError(
                f"{FLAT_PROJECTION!r} is the whole payload: it cannot be combined "
                "with a product name"
            )
        return products
    unknown = [name for name in products if name not in PRODUCTS]
    if unknown:
        raise ValueError(
            f"unknown payload product(s) {', '.join(unknown)}: use {ALL_PRODUCTS!r}, "
            f"{FLAT_PROJECTION!r} or a comma-separated subset of {', '.join(PRODUCTS)}"
        )
    return products


@dataclass(frozen=True)
class PayloadLayout:
    """Layout of the payload carried by the SPEAD item ``0x1800``.

    The layout is decided (see the module docstring): ``channels x 4 products``
    in the order :data:`PRODUCTS`, plus the frequency convention of the design.

    Parameters
    ----------
    word_dtype:
        Transport dtype of a payload word. ``">u4"`` matches the
        ``struct.unpack(">%dL", ...)`` reads of the controller script
        (``Observations/Uirapuru_24h_31082026/uirapuru_decimation8_1k.py``);
        the little-endian alternative is unverified.
    reorder:
        Apply :func:`reorder_frequency` to the product projections, so that a
        decoded frame is on the ascending axis the SDHDF metadata declares
        (932.683 -> 1307.317 MHz). Set it to ``False`` only to look at the raw
        bin order -- the products archived before 2026-09-21 are on that order.
        The :data:`FLAT_PROJECTION` is never reordered.
    """

    word_dtype: str = DEFAULT_WORD_DTYPE
    reorder: bool = True

    @property
    def dtype(self) -> np.dtype:
        """Transport dtype of a payload word."""
        return np.dtype(self.word_dtype)

    @property
    def products(self) -> tuple[str, ...]:
        """The four product names, in wire order per channel."""
        return PRODUCTS

    def words(self, payload: PayloadInput) -> np.ndarray:
        """Return the payload as a rectangular ``(n_cycles, 8)`` word array.

        This is the raw bus view -- use :meth:`channels` for the physical
        channels. A trailing partial cycle is discarded so the result is
        always rectangular.
        """
        buffer = as_bytes(payload)
        word_bytes = self.dtype.itemsize
        total = len(buffer) // word_bytes
        cycles = total // WORDS_PER_CYCLE
        flat = np.frombuffer(buffer, dtype=self.dtype, count=total)
        flat = flat[: cycles * WORDS_PER_CYCLE]
        return flat.reshape(cycles, WORDS_PER_CYCLE)

    def n_channels(self, payload: PayloadInput) -> int:
        """How many channels the payload carries (one per four words)."""
        size = len(as_bytes(payload)) // self.dtype.itemsize
        return size // WORDS_PER_CHANNEL

    def channels(self, payload: PayloadInput) -> dict[str, np.ndarray]:
        """Split the payload into its four products, one array per channel.

        The auto-correlations keep the unsigned transport dtype; the cross
        products are re-viewed as signed. The word size is unchanged, so no
        byte is touched -- only the interpretation of the same 32 bits.
        """
        buffer = as_bytes(payload)
        word_bytes = self.dtype.itemsize
        total = len(buffer) // word_bytes
        usable = (total // WORDS_PER_CHANNEL) * WORDS_PER_CHANNEL
        flat = np.frombuffer(buffer, dtype=self.dtype, count=usable)
        grid = np.ascontiguousarray(flat).reshape(-1, WORDS_PER_CHANNEL)
        signed = signed_view_dtype(self.dtype)
        parts: dict[str, np.ndarray] = {}
        for index, name in enumerate(PRODUCTS):
            column = grid[:, index]
            parts[name] = column.view(signed) if name in SIGNED_PRODUCTS else column
        return parts

    def spectrum(
        self,
        payload: PayloadInput,
        n_channels: int,
        projection: str = FLAT_PROJECTION,
    ) -> np.ndarray:
        """Project the payload onto ``n_channels`` float32 samples.

        ``projection`` is either :data:`FLAT_PROJECTION` (the words in wire
        order, for diagnostics: it mixes the four products and is *not*
        reordered) or one of :data:`PRODUCTS` -- ``"xx"`` for the total-power X
        spectrum, and so on. A product projection is reordered onto the
        ascending axis unless ``reorder=False`` (see :func:`reorder_frequency`).
        The result is zero-padded to ``n_channels``: a dump of this design
        carries 1024 channels, one heap per dump.

        See :meth:`spectra` for more than one product at once.
        """
        names = (FLAT_PROJECTION,) if projection == FLAT_PROJECTION else (projection,)
        # one projection is one row: the caller gets the plain 1-D spectrum
        return self.spectra(payload, n_channels, names).reshape(-1)

    def spectra(
        self,
        payload: PayloadInput,
        n_channels: int,
        products: Sequence[str] = PRODUCTS,
    ) -> np.ndarray:
        """Project the payload onto ``len(products) x n_channels`` float32 samples.

        This is the shape the recorder writes on the product axis of the SDHDF
        ``data`` array: row ``i`` is the spectrum of ``products[i]``, in the
        order asked for, and every row follows the same rules as
        :meth:`spectrum` (the auto-correlations unsigned, the crosses signed,
        the product projections reordered onto the SDHDF axis and zero-padded to
        ``n_channels``).

        ``("flat",)`` is the diagnostic exception: a single row of the raw wire
        words, never reordered.
        """
        names = tuple(products)
        values = np.zeros((len(names), int(n_channels)), dtype="f4")
        if names == (FLAT_PROJECTION,):
            words = np.frombuffer(as_bytes(payload), dtype=self.dtype)
            size = min(words.size, values.shape[1])
            values[0, :size] = words[:size].astype("f4")
            return values
        parts = self.channels(payload)
        unknown = [name for name in names if name not in parts]
        if unknown:
            raise ValueError(
                f"unknown payload product(s) {', '.join(unknown)}; "
                f"use {FLAT_PROJECTION!r} or one of {list(PRODUCTS)}"
            )
        for index, name in enumerate(names):
            column = parts[name]
            if self.reorder:
                column = reorder_frequency(column)
            size = min(column.size, values.shape[1])
            values[index, :size] = column[:size].astype("f4")
        return values
