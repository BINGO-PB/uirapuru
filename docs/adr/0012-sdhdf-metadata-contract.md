# ADR-0012 — SDHDF metadata contract (bingo-1.0): what the telescope owes the file

- **Status:** accepted for the telescope side (2026-09-21); the engine items below
  are **proposed** to [BINGO_SDHDF](https://github.com/BINGO-PB/BINGO_SDHDF)
- **Date:** 2026-09-21
- **Deciders:** Uirapuru/BINGO software group
- **Relates to:** [ADR-0010](0010-spead-acquisition-path.md) (acquisition path),
  [ADR-0011](0011-catalog-data-model.md) (catalog), the engine's
  `schemas/bingo_sdhdf_v1.0.json`, `docs/howtos/acquisition-session.md`

## Context

The first real session wrote a 122 MB SDHDF file with 29 761 integrations that
**validates** and whose metadata is still unusable:

| field in the file | was | why |
|---|---|---|
| `observation.UTC_END` | `b'None'` | nothing wrote it; the writer's docstring claimed it did |
| `band.NUMBER_OF_INTEGRATIONS` | 0 | nothing wrote it |
| `band.CHANNEL_WIDTH` | 0.0 | the plan did not declare it (schema default) |
| `band.NUMBER_OF_CHANNELS` | 1500 | schema default; the data has 1024 |
| `astronomy_data/frequency` | 980→1260 over 1024 | hard-coded `linspace` in the writer |
| `flags`/`weights` | `(1,2,1500,1)` | sized by the metadata; `data` is `(…,1,1024,1)` |
| `metadata/software_versions` | 0 rows | the engine leaves it empty by design |

Two facts about the engine drive the split of responsibility:

1. **Absent values are written as markers, by design.** `rows.coerce_value`
   returns `b"None"` for an absent string and `0` for an absent number, and the
   engine's file builder fills every table with the schema defaults before the
   observation metadata is merged over it. A field nobody writes keeps the
   default, so it is *our* job to write every fact we know, not the engine's to
   invent it.
2. **The metadata reaches the file through a fixed mapping** — `metadata["band"]`
   → `beam_0/metadata/band_parameters`, `["receiver"]` →
   `configuration/receiver_configuration`, and so on — and **a key the schema does
   not declare is ignored silently**. A typo in the plan is a missing fact in the
   product.

Everything the observation only learns *at the end* (when it ended, how many
integrations landed, the integration time the board actually delivered, which
software produced the file) therefore has to be written on close.

## Decision

### 1. The band's grid is the FFT's grid, and it is measured

The spectrum is the output of a 1024-point FFT centred on the ADC's DDC local
oscillator: **375 MHz over 1024 channels = 366.2109375 kHz per channel**,
symmetric about **1120 MHz**. The band edges are therefore `932.5` and
`1307.5` MHz, and the axis in the file carries the *channel centres*
(932.68 … 1307.32 MHz), which is the grid's definition, not a range invented by
the writer.

The 375 MHz is not a claim: the ramp probe measured the comb period at
**2.01 channels** — the ADC's ramp has $f_0 = 3\,\mathrm{GHz}/2^{12} =
0.7324$ MHz, which is exactly $2 \times 0.3662$ MHz. At 280 MHz over the same
1024 channels the period would be 2.68.

### 2. The writer owns the runtime facts

`uirapuru_record`'s SDHDF sink writes, on close: `UTC_END`,
`band_parameters.NUMBER_OF_INTEGRATIONS`/`PARTIAL_NUMBER_OF_INTEGRATIONS`,
`observation_parameters.UTC` and `INTEGRATION_TIME` (**measured**: the median
spacing of the SPEAD heap timestamps, not the requested value),
`controller_configuration.ACQUISITION_SOFTWARE_NAME`/`_VERSION` and the
`metadata/software_versions` rows (one per distribution in the pipeline). It also
names the product axis of `data` from what the stream carried (§5). It also
checkpoints the file on a time interval — 300 s by default, `--flush-seconds` —
because a session that only writes on close has nothing on disk to recover: an
unattended two-hour run would hold every frame in memory until the end. With no
band group in the metadata it falls back to
the design's own grid, and it warns when the declared channel count disagrees with
the one it writes — the mismatch that produced 1500-sized `flags` over a
1024-channel `data`.

### 3. The plan declares the rest

`observation.toml`'s `[metadata.*]` groups carry the hardware truth that the
backend cannot measure: the band grid, the instrument (FFT length, channel
bandwidth in **Hz**, the **SHA-256** of the `.fpg`), the receiver (one feed, one
received channel, the hash of the receiver diagram) and the project
description. The keys are checked against the schema — the plan is validated, not
hoped for. `band_parameters.NUMBER_OF_POLARISATIONS` sizes dimension 1 of
`data`, so what it declares is the *product* count (§5), not a count of
polarisations in the beam.

### 4. The recorded channel is a *composite* source, and the file has to say so

`UIRAPURU_REC_01` sends a single channel to the backend: the **sum** arm of a
4-port hybrid (`HH + VV` → LNAs → 980–1260 MHz filter → SKARAB), while the
difference arm (`HH - VV`) is terminated. The recorded spectrum is therefore
$(H+V)/\sqrt2$ — a 45° linear polarisation *formed by a hybrid*, not `H` and not
`V`. The schema's `POLARISATION_TYPE` (`I, Q, U, V, RR, LL, RL, LR, XX, YY`)
cannot express a composite source, and its default `XRYR` is not in that list
either, so the field is left **undeclared** here rather than asserted. With four
products on dimension 1 (§5) asserting one polarisation there would be worse,
and the names live in the `data` dataset's own `PRODUCT_TYPE` attribute instead.

### 5. Every product the board sends is recorded, on the product axis

The payload item `0x1800` carries **four products per channel** — `XX`, `YY`,
`Re XY*`, `Im XY*` — and one frame is one integration of all of them: the sink
writes them on **dimension 1 of `data`**, the axis the schema itself labels
`PRODUCT_TYPE` ("Product type, data array dimension 1") and sizes through
`band_parameters.NUMBER_OF_POLARISATIONS`, now `4`. Dropping the cross products
was a choice of the writer, not of the format — and the two halves of the cross
are what carries the phase a magnitude-only `xx` cannot.

Dimension 3 is the schema's *phase bin* (`PHASE_BIN`, `NUMBER_OF_BINS`), so it
stays at 1: reusing it for products would misread every consumer that looks for
pulsar bins there.

The axis is named where the schema allows it: the `data` dataset's **own
`PRODUCT_TYPE` attribute** carries the list the session declared
(`xx,yy,re_xy,im_xy`), and only when that list counts what the stream delivered —
otherwise the axis stays unnamed and the sink warns. `POLARISATION_TYPE` cannot
do this job at `|S4` (see §4).

The selection belongs to the session and travels the whole chain: the plan's
`[acquisition] payload_products` → `uirapuru-orchestrator --payload-products` →
both `uirapuru-acquire` (which products to project, one row per product per
frame) and `uirapuru-record` (which names to declare). The default is every
product; `flat` — the words as they arrive, which mixes the four into the
channel axis — remains available as a diagnostic and is never combined with
names.

### 6. What the engine owes (proposed to BINGO_SDHDF)

| change | why |
|---|---|
| `primary_header.OBSERVATION_TYPE`: `|S4` → `|S16` | the plan's `DRIFT-SCAN` arrives as `DRIF` |
| `primary_header.RECEIVER`: `|S8` → `|S32` | `UIRAPURU_REC_01` arrives as `UIRAPURU`; revisit `INSTRUMENT`/`OBSERVER`/`TELESCOPE`/`PROJECT_ID` (`|S8`) |
| `primary_header.DATE`: `|S4` with unit `YYYY-MM-DD-hh:mm:ss` → `|S19` | the schema contradicts itself; the field stays at the marker |
| `band_parameters.LABEL`: `|S4` → `|S16` | `band_0` does not fit |
| `band_parameters.POLARISATION_TYPE`: `|S4` → a product-type list | it cannot describe a correlator's set (`xx,yy,re_xy,im_xy`); the file uses the `data` dataset's `PRODUCT_TYPE` attribute in the meantime |
| a **channel-source** field or table | to declare each backend channel's origin and its composition, hybrids included |
| decide the `None` marker | whether an absent string should be `b"None"`, empty, or the field's default |

## Evidence

- **Readout geometry (hardware + model).** The four readout BRAMs are `xps:bram`
  with `addr_width = 9` → **512 words** each, hence a read must be 2048 B, not
  4096: the larger read crosses into the neighbouring block and, for
  `mem_right_0_1`, past the last mapped block, which is what produced the
  `Wishbone timeout` that looked like a wedged board. The model maps
  `mem_left_0_0`/`_0_1` to the **xx** accumulator and `mem_right_*` to **yy**.
- **The two halves are interleaved bins.** Each 512-word block carries one
  *product* and every other bin: the feature that falls at the middle of *both*
  blocks would sit at their *edges* if the blocks were the two halves of the
  band. So `interleave(left_0_0, left_0_1)` — the recipe in
  `pipelines/python/inpe_decimation8_1k.py` — is the array the script reads.
- **That array is not in channel order (decided, 2026-09-21).** Its middle holds
  the two *band edges*, folded: the DDC runs the full 375 MHz (`resampler 0`), so
  its two decimation-filter transitions must fall inside the span, and the only
  in-band instrumental feature is a wide, flat-bottomed depression centred on
  channel 511 — 128 channels (47 MHz) at 52 % of the band's median in the 2 h sky
  product, 108 channels below 75 % with the bottom at 29 % in the ramp capture.
  The ends of the array are the flattest, brightest part, i.e. the DDC centre
  (1120 MHz), and no analogue band edge shows anywhere in the span. What puts a
  frame on the ascending axis this metadata declares is the presentation of the
  controller script — `np.fft.fftshift(samples[::-1])`, the software half of the
  convention whose hardware half is the `fft_shift` register (`0x800f5074`,
  written as `1023` by the profile and by the script). The decoder now applies it:
  `uirapuru_acquire.receiver.payload.reorder_frequency`.
- **The *sign* of the axis is still a convention.** The shape's mirror symmetry
  cannot settle it — reversing the array moves the fold by one bin, which is what
  the `1023` register value is for. It is decidable because the two halves are
  *not* conjugate copies: in the 2 h sky product the narrow lines have no mirror
  twin (1024-i and 1023-i stay at +0.1..1.9 sigma while the lines reach
  +9 sigma) and the global asymmetry is 3.4 % against 0.3 % for the ramp. A
  signal of known frequency closes it: a CW tone, or the **GNSS/DME** allocations
  that fill 1164–1240 MHz (Galileo E5b / BeiDou B2 at 1207.14 MHz, GPS L2 at
  1227.60 MHz).

## What the rehearsals found (2026-09-21)

A 53-frame rehearsal through the whole chain (`gnss_rehearsal`, 53 frames in
60 s, `dropped=0`, SDHDF valid with 0 issues, registered with one product)
confirmed every field above and exposed three things that are no longer about
this repository alone:

1. **The SPEAD tick scale is unresolved.** The board delivers one heap per
   second (`acc_len` 366210 = 1.000 dump/s, measured), yet `0x9600` advances
   **12 499 520 ticks per second** while `0x9009` (`ts_scale`) says **32768** —
   so `sync_time + ticks/ts_scale`, the receiver's rule, cannot give the cadence
   (`0x9027` also steps by one per heap, and `0x9046` reports a 175 MHz clock).
   `INTEGRATION_TIME` is therefore taken from the session clock, with the
   disagreement logged; the *instrument* time needs its own fix, and until then
   a per-integration timestamp in a product would inherit the wrong scale.
2. **`flags`/`weights` keep the engine's template dimensions** —
   `(1, 2, 1500, 1)` against `data`'s `(n, 4, 1024, 1)`. The band's metadata is
   right (1024 channels, four products); the flag/weight arrays are sized by the
   schema template in the engine's `build_document`, so a band that is not
   1500 × 2 stays internally inconsistent — and with a product axis of 4 the
   mismatch is on both the channel and the product dimension. Engine side.
3. **The acquisition step does not configure the board.** The acquisition
   service dies with `ModuleNotFoundError: No module named 'casperfpga'`
   (`uirapuru_acquire/skarab/adapters/casperfpga_adapter.py`) and the session
   only records because the board was already configured and streaming. That is
   tolerable for a supervised run and a hazard for an unattended one.
4. **A frequency-fixed feature is not a noise problem.** The 13-minute
   reconnaissance (`gnss_2h.hdf`, 757 one-second integrations) put the
   per-channel noise at 0.16 % in a single integration and 0.006 % in the mean,
   so noise is not what hides the expected ~1 % GNSS plateau: the spectrum's own
   structure is -- and structure does not average down. Masking a 174-channel
   region and fitting a polynomial on the rest leaves a bump inside the mask for
   *either* hypothesis (+41 % with the direct mask, +38 % with the mirrored one),
   so that test is symmetric by construction and cannot decide. Separating the
   plateau needs a **bandpass model** (the DDC LO moved and the two spectra
   compared in RF, a laboratory sweep of the chain, or a spline validated on a
   control region), not more integration time.

## Consequences

- The product is self-consistent: one channel count, an axis that matches the
  data, counts that match the frames, timestamps that exist, and the software
  identity recorded.
- **Nothing the board measured is thrown away on the way in:** the four
  products of the correlator are all in the file, named on the product axis, so a
  calibration or a phase analysis does not have to go back to the raw payload.
- Until the engine changes land, `OBSERVATION_TYPE` and `RECEIVER` remain
  truncated and `DATE` remains at the marker: the file is honest about what it
  cannot yet say, rather than wrong about what it can.
- Adding the channel-source declaration is a prerequisite for publishing a
  calibrated spectrum of a hybrid-composed channel.
