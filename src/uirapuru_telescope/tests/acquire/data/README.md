# `tests/acquire/data/` — reference capture for the SPEAD payload

`test_spead_payload_inaf_pending.py` is **skipped** until a real INAF capture
lands here. This directory documents exactly what to drop and in what shape.

## What to drop

| File | Content |
| --- | --- |
| `inaf_capture.bin` | Raw bytes of the addressed data item `0x1800` of **one** heap: `8192` bytes (2048 words = 512 channels of four products). If the capture has several heaps, the first one is enough. |
| `inaf_capture.md` | Free-form note with the reference decode: the channel counts reported by the INAF reference for this heap, the per-product values (`XX`, `YY`, `Re XY*`, `Im XY*`) and the frequency axis if it is known. |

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
