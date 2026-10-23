# uirapuru-telescope — Uirapuru/BINGO control & acquisition applications

uv workspace (multi-member) with the four applications that drive a Uirapuru
observation on the SKARAB backend. The SDHDF file format itself is **not** here:
the data engine is the standalone [`bingo_sdhdf`](https://github.com/BINGO-PB/BINGO_SDHDF)
project, consumed as a dependency.

| Member | Package | App role |
|---|---|---|
| `apps/uirapuru_control` | `uirapuru-control` | control plane: scheduler, telemetry, metrics, launcher, status/recovery |
| `apps/uirapuru_acquire` | `uirapuru-acquire` | SKARAB controller/configurator + data source (BRAM/SPEAD) |
| `apps/uirapuru_record` | `uirapuru-record` | acquisition software / data server → SDHDF + catalog |
| `apps/uirapuru_orchestrator` | `uirapuru-orchestrator` | spawns and supervises acquire + record |

Data flows **board → acquire → record**; `uirapuru_control` plans, launches and
supervises the whole chain:

```
uirapuru_control run --plan observation.toml
  └─ uirapuru-orchestrator
       ├─ uirapuru-skarab-control   (Python 2.7 in the field; emits SPEAD)
       ├─ uirapuru-acquire          (Python 3 SPEAD receiver → URPU frames)
       └─ uirapuru-record           (URPU → SDHDF + catalog)
```

## Environment

```bash
uv sync                                     # meta + members (+ dev group)
uv run pytest                               # acquire/control/record/orchestrator
uv run uirapuru_control --help
uv run uirapuru-acquire --help
```

`uirapuru_record` consumes `bingo-sdhdf` and `bingo-sdhdf-files` as **git
dependencies** of the standalone engine repository (see
`[tool.uv.sources]` in `pyproject.toml`), plus `uirapuru-catalog` — the sibling
project `src/uirapuru_catalog/` of *this* repository, so a plain path source.
To develop against a local engine checkout, replace the two git entries with
`{ path = "/path/to/BINGO_SDHDF" }` and
`{ path = "/path/to/BINGO_SDHDF/bingo_sdhdf_files" }`, then re-run `uv lock`.
To move to a newer engine revision: `uv lock --upgrade-package bingo-sdhdf
--upgrade-package bingo-sdhdf-files`.

> **Engine revision:** the recorder's incremental contract (below) needs the
> engine's `append_integrations`/`finish_sdhdf`/`BandShape` and the band's
> ``time``/``frequency`` axes (engine repository, `docs/adr/0011`). That
> revision is **published**: `uv.lock` pins `bingo-sdhdf` and
> `bingo-sdhdf-files` at the engine `main` that carries it. The recorder also
> runs against the engine that replaced the MJD `time` axis with seconds since
> `UTC_START` (ADR-0011 §3): it detects which scale the installed engine writes
> from the file's own `UNIT` attribute, so bumping the pin needs no code change.

## What the recorder writes

Following the engine's contract (ADR-0011 in the engine repository):

- **it appends.** Every flush adds only the frames received since the last one
  through `bingo_sdhdf.factory.append_integrations`: the waterfall, its `time`
  axis and its `frequency` axis grow *in place*, so a flush costs the
  frames it adds instead of the file recorded so far (measured: ~660 ms to
  rewrite a 70 MB session against ~1 ms to append one integration);
- **it records time.** `astronomy_data/time` (and `calibrator_data/time`) carry
  the instant of each integration, converted from the UNIX timestamp the
  receiver rebuilds from the SPEAD immediates. The recorder writes **seconds
  since the file's `UTC_START`** (the scale of engine ADR-0011 §3, which keeps a
  sub-second cadence strictly increasing) and follows the unit the file
  declares: a session file written before that engine revision carries MJD days
  (`UNIT = "d"`) and keeps being appended in days, so one axis never mixes two
  scales. A pass added to a session keeps **the session's** `UTC_START` as the
  origin, not the one its own metadata declares. The channel axis comes from
  the band the observation metadata declares (`CENTRE_FREQUENCY` and
  `CHANNEL_WIDTH`, or the `LOW_FREQUENCY`/`HIGH_FREQUENCY` edges);
- **it declares what it records.** The file is created with
  `BandShape(channels=nchannels, polarisations=1)`, so the arrays, the
  `band_parameters` row and the data agree — instead of the template's
  1500 x 2 — and `NUMBER_OF_INTEGRATIONS` follows every append;
- **it closes the session.** Once the last flush is in, `OBSERVATION_STATUS`
  and `UTC_END` are stamped and a history row says what was recorded. A file
  that still says `open` is a session whose acquisition did not finish, and
  `bingo-sdhdf-files repair <file>` finishes it (status, `UTC_END`, history,
  `--rebuild-layout` for files written before the layout existed).

The SKARAB-side layer of `uirapuru_acquire` (`src/uirapuru_acquire/skarab/`)
plus the shared `frame`/`ports`/`*_stream_server` modules stay in the
**Python 2.7 + Python 3 common subset** — the field runtime uses the conda
Python 2.7 environment built by the repository root `Makefile`
(`make skarab_py27_venv`). `tests/acquire/test_py27_syntax.py` guards that.

## Layout

```
src/uirapuru_telescope/       uv workspace root (this meta-package)
├── apps/<app>/               one member per application
├── examples/                 reference observation plan (observation.toml)
└── tests/                    acquire / control / record / orchestrator
```

The notebooks that drive this workspace live at the **repository root**
(`notebooks/`), next to `observations/`: they find the checkout by walking up
from their own directory, so they are not tied to `src/`.

Quality gates (same conventions as the SDHDF engine): `ruff check .`,
`ruff format --check .`, `mypy`, `pytest` and the module-docstring header check
(`tools/check_module_header.py`, run by pre-commit and CI).
