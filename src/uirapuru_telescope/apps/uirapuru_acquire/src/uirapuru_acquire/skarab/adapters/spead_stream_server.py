"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/adapters/spead_stream_server.py

SPEAD stream server: emits the frames produced by the acquisition controller
as SPEAD heaps over UDP, using the INAF / SPEAD-64-48 item map captured from
the real acquisition chain (see ``docs/plans/e2e_notebook.md`` section 5.2).

For the SPEAD-64-48 flavour ``spead2`` generates the heap bookkeeping items
itself (``0x8001`` heap counter, ``0x8002`` heap length, ``0x8003`` payload
offset, ``0x8004`` payload length), so this adapter only publishes the
metadata immediates and the raw payload:

- ``0x9009`` timestamp scale (32768 Hz)
- ``0x9011`` centre frequency
- ``0x9015`` integration length
- ``0x9027`` sync time
- ``0x9046`` reference clock (Hz)
- ``0x9600`` heap timestamp
- ``0x1800`` payload: raw unsigned 32-bit words (``bin_pt = 0``), 8192 bytes
  per heap word (2048 words).

**Known gap -- the fake payload is still flat.** This emitter packs the products
of an incoming frame in consecutive blocks (block ``i`` = product ``i``, each
``nchannels`` words), while the receiver decodes the layout the hardware really
uses: each clock cycle carries **two channels of four products** -- ``XX``,
``YY``, ``Re XY*``, ``Im XY*`` (see ``receiver/payload.py``). The loopback
therefore exercises the plumbing, not the channel/product layout. Closing the
gap needs one reconciliation first: ``8192 B`` is **512** channels of four
products, while the observation plan says ``nchannels = 1024``.

The 48-bit immediate slots only inline values whose dtype fits in six bytes:
with a 64-bit dtype ``spead2`` silently falls back to *pointers into the
payload area*, which would move the payload start away from address 0 (the
INAF capture has ``0x1800 == 0``). The metadata items therefore use
``>u4`` and the heap timestamp is expressed in ticks since ``sync_time``
(standard for the CASPER digitiser chain), which also keeps it inside 32 bits
for sessions shorter than ~36 h.

Written in the Python 2.7 + 3.x common subset: no type annotations,
f-strings or dataclasses.

# BINGO Collaboration
# @BINGO-PB
"""

import numpy

from uirapuru_acquire.frame import unpack_frame
from uirapuru_acquire.ports import StreamServer

_DEFAULT_BUFFER = 1 << 24  # 16 MiB send buffer

# INAF / SPEAD-64-48 item ids.
ID_PAYLOAD = 0x1800
ID_TS_SCALE = 0x9009
ID_CENTRE_FREQ = 0x9011
ID_INT_TIME = 0x9015
ID_SYNC_TIME = 0x9027
ID_CLOCK = 0x9046
ID_TIMESTAMP = 0x9600

# Transport constants of the Uirapuru digitiser chain.
PAYLOAD_WORD_BYTES = 8192
#: bus_create input width; the real payload packs four products per channel, so
#: one cycle advances two channels (see receiver/payload.py)
WORDS_PER_CYCLE = 8
TIMESTAMP_SCALE_HZ = 32768
CLOCK_HZ = 175000000

# 48-bit immediate slots: only dtypes of up to six bytes are encoded inline.
IMMEDIATE_DTYPE = numpy.dtype(">u4")

_U32_MAX = 4294967295.0
_TICKS_MAX = 0xFFFFFFFF


class SpeadStreamServer(StreamServer):
    """Emits acquisition frames as INAF SPEAD-64-48 heaps over UDP."""

    def __init__(self, nchannels=1024, n_pols=2, centre_freq=0,
                 integration_time=1, clock_hz=CLOCK_HZ,
                 payload_word_bytes=PAYLOAD_WORD_BYTES, sync_time=0,
                 logger=None):
        self._nchannels = int(nchannels)
        self._n_pols = max(1, int(n_pols))
        self._centre_freq = int(centre_freq)
        self._int_time = int(integration_time)
        self._clock_hz = int(clock_hz)
        self._payload_bytes = int(payload_word_bytes)
        self._payload_words = self._payload_bytes // 4
        self._sync_time = int(sync_time)
        self._logger = logger
        self._spead2 = None
        self._thread_pool = None
        self._stream = None
        self._group = None
        self._flavour = None
        self.sent = 0

    @property
    def sync_time(self):
        """Epoch (UNIX seconds) the heap timestamps are counted from."""
        return self._sync_time

    def _ticks(self, timestamp):
        """Convert a UNIX timestamp into 32768 Hz ticks since ``sync_time``."""
        if not self._sync_time:
            self._sync_time = int(timestamp)
            self._group[ID_SYNC_TIME].value = self._sync_time
        ticks = int(round((float(timestamp) - self._sync_time) * TIMESTAMP_SCALE_HZ))
        return max(0, min(ticks, _TICKS_MAX))

    def open(self, target_host, target_port, buffer_size=_DEFAULT_BUFFER):
        import spead2
        import spead2.send

        self._spead2 = spead2
        self._flavour = spead2.Flavour(4, 64, 48, 0)
        self._thread_pool = spead2.ThreadPool()
        config = spead2.send.StreamConfig(rate=0.0, max_packet_size=9000)
        self._stream = spead2.send.UdpStream(
            self._thread_pool,
            [(str(target_host), int(target_port))],
            config,
            int(buffer_size),
        )
        self._group = spead2.send.ItemGroup()
        self._add_items(self._group)
        if self._logger is not None:
            self._logger.info("emitting SPEAD (INAF 64-48) to %s:%s",
                              target_host, target_port)

    def _add_items(self, group):
        """Declare the INAF item map on ``group``."""
        u48 = IMMEDIATE_DTYPE
        group.add_item(ID_TS_SCALE, "ts_scale", "timestamp scale (Hz)",
                       (), u48, value=TIMESTAMP_SCALE_HZ)
        group.add_item(ID_CENTRE_FREQ, "centre_freq", "centre frequency",
                       (), u48, value=self._centre_freq)
        group.add_item(ID_INT_TIME, "int_time", "integration length",
                       (), u48, value=self._int_time)
        group.add_item(ID_SYNC_TIME, "sync_time", "sync time",
                       (), u48, value=self._sync_time)
        group.add_item(ID_CLOCK, "clock", "reference clock (Hz)",
                       (), u48, value=self._clock_hz)
        group.add_item(ID_TIMESTAMP, "timestamp", "heap timestamp",
                       (), u48, value=0)
        group.add_item(ID_PAYLOAD, "payload", "raw payload",
                       (self._payload_bytes,), numpy.dtype(">u1"),
                       value=numpy.zeros(self._payload_bytes, dtype=">u1"))

    def _payload(self, spectra):
        """Pack spectra into raw unsigned 32-bit payload words (flat layout).

        ``spectra`` is one spectrum or one per product (2-D, product major); see
        the module docstring: this is a *flat* packing (one block per product),
        not the four-products-per-channel layout of the board.
        """
        data = numpy.asarray(spectra, dtype="f8")
        if data.ndim == 1:
            data = data.reshape(1, -1)
        words = numpy.zeros(self._payload_words, dtype=">u4")
        for index in range(min(self._n_pols, data.shape[0])):
            counts = numpy.rint(data[index])
            counts = numpy.clip(counts, 0.0, _U32_MAX).astype(">u4")
            size = min(counts.size, self._nchannels)
            start = index * self._nchannels
            if start + size > self._payload_words:
                break
            words[start:start + size] = counts[:size]
        return words.view(numpy.dtype(">u1"))

    def send(self, frame):
        """Unpack a URPU frame and emit it as one SPEAD heap."""
        if self._stream is None or self._group is None:
            return
        acc_n, timestamp, spectra = unpack_frame(frame)
        self._group[ID_TIMESTAMP].value = self._ticks(timestamp)
        self._group[ID_PAYLOAD].value = self._payload(spectra)
        heap = self._spead2.send.Heap(self._flavour)
        for item in self._group.values():
            heap.add_item(item)
        self._stream.send_heap(heap, cnt=int(acc_n))
        self.sent += 1

    def close(self):
        if self._thread_pool is not None:
            self._thread_pool.stop()
        self._stream = None
        self._group = None
        self._thread_pool = None
