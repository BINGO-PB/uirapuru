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
