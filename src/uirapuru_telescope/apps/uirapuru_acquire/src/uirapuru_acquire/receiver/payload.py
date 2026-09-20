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

Still open (a short ``.pcap`` settles it)
-----------------------------------------
1. **byte order** inside each 32-bit word (``>u4`` vs ``<u4``) -- the only
   parameter left in :class:`PayloadLayout`;
2. **channels per heap**: ``8192 B`` is 2048 words = **512 channels** of four
   products, which does *not* match ``nchannels = 1024`` of the observation
   plan -- either the SPEAD path carries 512 channels per heap, or one heap
   holds only part of the band;
3. **frequency order against the BRAM path**: the controller script reads
   ``mem_left_0_*``, interleaves the two blocks and applies
   ``np.fft.fftshift(samples[::-1])``; whether a SPEAD payload is the same
   memory image (and therefore owes the same treatment) is unconfirmed.

``tests/acquire/test_spead_payload_inaf_pending.py`` holds the conformance
tests that the capture will unlock; ``tests/acquire/test_spead_payload.py``
only tests this module against itself.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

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

PayloadInput = bytes | bytearray | memoryview | np.ndarray


def signed_view_dtype(word_dtype: np.dtype) -> np.dtype:
    """Return the two's-complement dtype of the same width and byte order."""
    return np.dtype(f"i{word_dtype.itemsize}").newbyteorder(word_dtype.byteorder)


def as_bytes(payload: PayloadInput) -> bytes:
    """Return ``payload`` as plain ``bytes`` without an extra copy when possible."""
    if isinstance(payload, np.ndarray):
        return payload.tobytes()
    return bytes(payload)


@dataclass(frozen=True)
class PayloadLayout:
    """Layout of the payload carried by the SPEAD item ``0x1800``.

    The layout is decided (see the module docstring): ``channels x 4 products``
    in the order :data:`PRODUCTS`. The single parameter left is the transport
    dtype, because the byte order inside each word is still pending a ``.pcap``.

    Parameters
    ----------
    word_dtype:
        Transport dtype of a payload word. ``">u4"`` matches the
        ``struct.unpack(">%dL", ...)`` reads of the controller script
        (``Observations/Uirapuru_24h_31082026/uirapuru_decimation8_1k.py``);
        the little-endian alternative is unverified.
    """

    word_dtype: str = DEFAULT_WORD_DTYPE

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
        order, what the receiver has always forwarded downstream) or one of
        :data:`PRODUCTS` -- ``"xx"`` for the total-power X spectrum, and so on.
        The result is zero-padded to ``n_channels``: how many channels a heap
        carries is still open (see the module docstring).
        """
        if projection == FLAT_PROJECTION:
            words = np.frombuffer(as_bytes(payload), dtype=self.dtype)
        else:
            parts = self.channels(payload)
            if projection not in parts:
                raise ValueError(
                    f"unknown payload projection {projection!r}; "
                    f"use {FLAT_PROJECTION!r} or one of {list(PRODUCTS)}"
                )
            words = parts[projection]
        values = np.zeros(int(n_channels), dtype="f4")
        size = min(words.size, values.size)
        values[:size] = words[:size].astype("f4")
        return values
