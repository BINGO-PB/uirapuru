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
recorded polarisation product, the hash of the receiver diagram) and the project
description. The keys are checked against the schema — the plan is validated, not
hoped for.

### 4. The recorded channel is a *composite* source, and the file has to say so

`UIRAPURU_REC_01` sends a single channel to the backend: the **sum** arm of a
4-port hybrid (`HH + VV` → LNAs → 980–1260 MHz filter → SKARAB), while the
difference arm (`HH - VV`) is terminated. The recorded spectrum is therefore
$(H+V)/\sqrt2$ — a 45° linear polarisation *formed by a hybrid*, not `H` and not
`V`. The schema's `POLARISATION_TYPE` (`I, Q, U, V, RR, LL, RL, LR, XX, YY`)
cannot express a composite source, and its default `XRYR` is not in that list
either, so the field is left **undeclared** here rather than asserted.

### 5. What the engine owes (proposed to BINGO_SDHDF)

| change | why |
|---|---|
| `primary_header.OBSERVATION_TYPE`: `|S4` → `|S16` | the plan's `DRIFT-SCAN` arrives as `DRIF` |
| `primary_header.RECEIVER`: `|S8` → `|S32` | `UIRAPURU_REC_01` arrives as `UIRAPURU`; revisit `INSTRUMENT`/`OBSERVER`/`TELESCOPE`/`PROJECT_ID` (`|S8`) |
| `primary_header.DATE`: `|S4` with unit `YYYY-MM-DD-hh:mm:ss` → `|S19` | the schema contradicts itself; the field stays at the marker |
| `band_parameters.LABEL`: `|S4` → `|S16` | `band_0` does not fit |
| a **channel-source** field or table | to declare each backend channel's origin and its composition, hybrids included |
| decide the `None` marker | whether an absent string should be `b"None"`, empty, or the field's default |

## Evidence

- **Readout geometry (hardware + model).** The four readout BRAMs are `xps:bram`
  with `addr_width = 9` → **512 words** each, hence a read must be 2048 B, not
  4096: the larger read crosses into the neighbouring block and, for
  `mem_right_0_1`, past the last mapped block, which is what produced the
  `Wishbone timeout` that looked like a wedged board. The model maps
  `mem_left_0_0`/`_0_1` to the **xx** accumulator and `mem_right_*` to **yy**.
- **The two halves are interleaved bins.** Each 512-word block has the notch (the
  DDC's LO) at *its own* middle, so `interleave(left_0_0, left_0_1)` — the
  recipe in `pipelines/python/inpe_decimation8_1k.py` — is the ascending
  1024-channel order, and the payload already arrives *centred*: the extra
  `[::-1]` + `fftshift` of that script would rotate the band by half.
- **The mirror axis.** The ramp's spectrum is symmetric about channel 510 to four
  digits (`xx[0] == xx[1020]`, `xx[1] == xx[1019]`, asymmetry index 0.0000): the
  band is very nearly its own mirror, so the *direction* of the axis may not be a
  property of a magnitude spectrum at all. The test is a signal whose frequency
  is known independently — a CW tone, or the **GNSS** allocations inside the band
  (GPS L2 at 1227.60 MHz, GLONASS L2 ≈ 1246 MHz, Galileo E5b / BeiDou B2 at
  1207.14 MHz): under "channel 0 = 932.5 MHz" that near-contiguous 1197–1260 MHz
  plateau lands in channels 721–894, and inverted it lands in 129–302. The
  13-minute reconnaissance could **not** separate them — see below — so the
  direction stays open, and if the halves are mirrors of each other the direction
  becomes a convention (the DDC's mix sign and the FFT's bin order) whose sign
  lives in the *cross* products (`im_xy` is antisymmetric about the centre, and
  the SDHDF carries only `xx` today).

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
   `(1, 2, 1500, 1)` against `data`'s `(n, 1, 1024, 1)`. The band's metadata is
   right (1024 channels, one product); the data arrays are sized by the schema
   template in the engine's `build_document`, so a band that is not 1500 × 2
   stays internally inconsistent. Engine side.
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
- Until the engine changes land, `OBSERVATION_TYPE` and `RECEIVER` remain
  truncated and `DATE` remains at the marker: the file is honest about what it
  cannot yet say, rather than wrong about what it can.
- Adding the channel-source declaration is a prerequisite for publishing a
  calibrated spectrum of a hybrid-composed channel.
