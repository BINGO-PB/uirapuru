# `tests/acquire/data/` — reference capture for the SPEAD payload

`test_spead_payload_inaf_pending.py` is **skipped** until a real INAF capture
lands here. This directory documents exactly what to drop and in what shape.

## What to drop

| File | Content |
| --- | --- |
| `inaf_capture.bin` | Raw bytes of the addressed data item `0x1800` of **one** heap: `8192` bytes (2048 words = 512 channels of four products). If the capture has several heaps, the first one is enough. |
| `inaf_capture.md` | Free-form note with the reference decode: the channel counts reported by the INAF reference for this heap, the per-product values (`XX`, `YY`, `Re XY*`, `Im XY*`) and the frequency axis if it is known. |

## Already here: the packets of 2026-09-21

| File | Content |
| --- | --- |
| `inaf_2026-09-21_20pkts.bin` | 20 datagrams straight off the 40GbE (board `10.10.20.101:10000` into `10.10.20.1:8512`), each stored as a `uint32` big-endian length followed by the datagram (`8288` B). |
| `inaf_2026-09-21_itemlike_payload.bin` | 8 datagrams of the same stream whose payload happens to carry bytes that look like item pointers (`0x8004` among them). The receiver rejected every one of them while its pointer walk still ran past the payload boundary. |

They are the evidence behind `uirapuru_acquire.receiver.spead_packets` and are
read by `tests/acquire/test_spead_packets.py`. What they measured:

| Question | Answer |
| --- | --- |
| Packets per heap | exactly **2**, offsets `0` and `8192` |
| Payload per heap | **16384** B = 1024 channels x 4 products x 4 B (not 512 channels) |
| `0x8002` (heap length) declared | **524288** B -- the firmware never sends it, so nothing can wait for it |
| Packet header | 8 bytes, then 11 item entries of 8 bytes, then the payload |

Because the declaration never completes, `spead2` drops every heap (or, with
`contiguous_only=False`, hands over an `IncompleteHeap` whose payload is not
reachable). That is why the receiver parses the datagrams itself; see the module
docstring of `spead_packets.py` and the amendment of
[ADR-0010](../../../../../docs/adr/0010-spead-acquisition-path.md).

The second capture is the evidence behind the **boundary rule** in
`parse_packet`. The pointer list carries **11** items and `0x8004` is the
**fourth** of them, so "walk until the pointer that fills the datagram" never
stops where the payload begins: it reads the payload's own bytes as pointers. A
payload word that looks like `0x8004` overwrote the payload length (the datagram
was rejected, the heap lost a packet, and its frame came out with the upper half
of the band zeroed), one that looks like `0x8003` sized a buffer by it (the
`MemoryError` of `15e1baf`) and one that looks like `0x8001` moved the heap
counter (the silent wedge of a take, `5cac676`). The walk now stops at
`len(data) - payload_length`; measured after the fix, **301 of 301 datagrams
accepted in 150 s** where the same listener had rejected 8 of 481 before.

Still open, and what `inaf_capture.bin` would settle: the **byte order** inside
each 32-bit word, and whether the payload is the raw memory image of
`mem_left_0_*`.

## How to obtain it

The three open questions (byte order, channels per heap, and whether the payload
is the raw memory image of `mem_left_0_*`) are all answered by **one short
`.pcap`** of the live stream:

```bash
# on the machine that receives the SKARAB SPEAD stream
tcpdump -i <40GbE interface> -s 0 -w /tmp/spead.pcap 'udp port 9999'
```

Then extract the payload of the first heap: it is the `8192` bytes that follow
the `8`-byte header plus the `11` item entries (`8` bytes each) of the
datagram, exactly as asserted by
`tests/acquire/test_spead_stream_server.py::test_packet_layout_matches_the_inaf_item_map`.

## After dropping the files

1. Remove the module-level `pytestmark = pytest.mark.skip(...)` from
   `test_spead_payload_inaf_pending.py`.
2. The tests will fail one by one with the question each one needs answered;
   replace each `_unresolved(...)` call with the real assertion.
3. Whatever the answers turn out to be, they belong in the constants of
   `uirapuru_acquire.receiver.payload` (`DEFAULT_WORD_DTYPE`, and the layout
   constants if the capture contradicts them) — **not** hardcoded in the decoder.
