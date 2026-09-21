# API

The public surfaces of the repository, in the order you meet them. Details live
in the docstrings (module headers follow [`AGENTS.md`](https://github.com/BINGO-PB/uirapuru/blob/main/AGENTS.md) §2);
this page is the map.

## Console scripts

| Command | Distribution | Runs on | What it is |
|---|---|---|---|
| `uirapuru_control` | `uirapuru-control` | Python 3.11+ | the control plane: scheduler, telemetry, metrics, launcher |
| `uirapuru-orchestrator` | `uirapuru-orchestrator` | Python 3.11+ | spawns and supervises acquire + record |
| `uirapuru-acquire` | `uirapuru-acquire` | Python 3.11+ | SKARAB configurator + data source (BRAM/SPEAD receiver) |
| `uirapuru-skarab-control` | `uirapuru-acquire` | **Python 2.7** | the field CLI of the SKARAB layer (runs on the acquisition machine) |
| `uirapuru-record` | `uirapuru-record` | Python 3.11+ | acquisition software / data server → SDHDF + catalog |
| `uirapuru-catalog` | `uirapuru-catalog` | Python 3.11+ | the facility catalog |

### The two layers of `uirapuru_acquire` (who starts whom)

`uirapuru_acquire` is one distribution with two runtimes, and that split is why
the field machine has two interpreters:

| Layer | Runs on | What it is | Started by |
|---|---|---|---|
| `uirapuru_acquire/skarab/` | **Python 2.7** (the field venv, `[skarab] python`) | the SKARAB layer: `casperfpga`, `progska`, the device profile, the field contract script | `uirapuru_control`'s launcher, or the orchestrator's `--acquire-python` |
| `uirapuru_acquire/receiver/` | Python 3.11+ | the SPEAD client: reads the INAF heaps and forwards `URPU` frames to the recorder | `uirapuru-orchestrator`, with the Python 3 interpreter of the workspace |

The orchestrator spawns the receiver and `uirapuru_record` with Python 3, and the
SKARAB control app with `--acquire-python` — the plan's `[skarab] python`, the
venv that has `casperfpga`. A run that talks to real hardware checks that
interpreter **before** the chain starts: the wrong one is an error the operator
can fix, not a `ModuleNotFoundError` from inside a child while the recorder waits
for a stream (`--simulate` drives the fake board, which is Python 3 code, and
skips the check).

## Catalog CLI
```bash
uirapuru-catalog --help
```

| Group | Commands | What |
|---|---|---|
| `db` | `init`, `status`, `upgrade` | schema lifecycle: provision, inspect, apply the Alembic migrations |
| `add` | `site`, `facility`, `project`, `person`, `account`, `antenna`, `feed`, `receiver`, `backend`, `host`, `mode` | the inventory: who, where, which hardware, and which mode (bitstream × registers × script) |
| `import` | `firmware`, `profile`, `script`, `design` | the artefacts of a design, read from the files the SKARAB toolchain already generates; `design` defines the mode in one step |
| `run` | `open`, `pass`, `close`, `show`, `snapshot`, `report`, `pointing` | the lifecycle of an execution; `open --plan` stores the plan as a **hashed snapshot**, not as a path |
| — | `runs`, `products`, `inventory`, `artefacts`, `modes` | listings |
| — | `verify` | re-hash the registered products **and** the artefacts a run's mode declares |

The database is taken from `--db-url`, then `UIRAPURU_CATALOG_DB_URL`, then a
local `catalog.db`. See [Installation](../installation.md), and the bootstrap of
a fresh database in the
[first run runbook](https://github.com/BINGO-PB/uirapuru/blob/main/observations/first_run/README.md).

## Control CLI

```bash
uirapuru_control run --plan observation.toml [--dry-run]
uirapuru_control status
uirapuru_control check-remote
uirapuru_control skarab stats   --plan observation.toml
uirapuru_control skarab acquire --plan observation.toml [--dry-run]
uirapuru_control skarab stop    --plan observation.toml
uirapuru_control skarab session --plan observation.toml [--simulate]
```

`observation.toml` is the single source of truth of a run (session,
acquisition decisions, control-plane runtime, observation series and SDHDF
metadata); see [Control plane](../howtos/control-plane-quickstart.md).

The `skarab` verbs are the field side: `acquire`, `stop` and `stats` call the
Python 2.7 contract below — locally or over ssh, as `[launcher] kind` decides —
and exit `2` when the plan cannot be used (no `[skarab]` section, a missing
profile). `session` runs the whole chain for the plan's observation series: the
control plane, the orchestrator, the acquisition and the recording, leaving the
SDHDF and the catalog row behind.

Two names in the plan are the **catalog's**: `[acquisition] device` is the
`backend` inventory row (the board) and `[acquisition] device_profile` is the
`backend_mode` (bitstream × register map × script). Both travel to the recorder,
which links the run to them; an unregistered name costs a warning, never the
recording. See the
[first run runbook](https://github.com/BINGO-PB/uirapuru/blob/main/observations/first_run/README.md).

## Acquisition script — the field contract

`pipelines/python/uirapuru_decimation8_1k.py` (Python 2.7) is the interface the
control routine talks to. It is a **configurator and enunciator**: it writes the
configuration and points the stream, and never reads data.

```bash
python uirapuru_decimation8_1k.py --payload req.json     # or '-' to read stdin
python uirapuru_decimation8_1k.py --stats --skarab <ip>  # read-only ping
python uirapuru_decimation8_1k.py --stop  --skarab <ip>  # end the operation
python uirapuru_decimation8_1k.py --dry-run              # validate, no hardware
python uirapuru_decimation8_1k.py --print-config         # effective config (YAML)
```

| | |
|---|---|
| **In** | `--payload <file>|-`: JSON or YAML with the requested configuration. Precedence: code defaults < payload < CLI arguments |
| **Out (stdout)** | exactly one JSON object, also on failure |
| **Log** | human-readable, on stderr |
| **Exit** | `0` ok · `1` execution failure · `2` invalid payload (not a hardware error) |

The three actions are mutually exclusive, `--acquire` being the default. The
result JSON carries `script`, `action`, `mode`, `status`, `error`, `exit_code`,
`started_utc`, `finished_utc`, `duration_s`, `payload`, `payload_sha256`,
`skarab{ips,fpg_file,fpg_uploaded}`, `adc{...}`, `spead{enabled,destinations}`,
`registers{applied,skipped}`, `pulses{applied,skipped}`,
`stream{register,checked,first,second,running}`, `yellow_blocks` and
`warnings[]` — plus `adc_output_disabled` and `memory_map` for `--stop`, and
`board{...}` and `design{...}` for `--stats`.

Register access is documented for each design in
`pipelines/yaml/<design>.yaml` (`access` read/write/pulse, width, default,
minimum, description), generated from the bitstream by `make pipeline_doc`.
That YAML — not this page — is the contract of a design; the payload references
its register names.

## Field entry points

Everything on the Python 2.7 side is invoked through `make`:
[Make targets](../howtos/makefile-targets.md) documents each target and its
variables. `make help` prints the same list from the Makefile itself.

## Ports and modules

If you are extending the applications, these are the seams; each is a
`typing.Protocol` so an adapter can be replaced without touching the use case.

| Port | Responsibility | Implementations |
|---|---|---|
| `uirapuru_catalog.ports.catalog` | the catalog operations the applications use | SQL (SQLModel/Alembic), PostgreSQL |
| `uirapuru_record.ports.sink` | where the recorded products go | SDHDF writer |
| `uirapuru_record.ports.registrar` | registering a run and its products | catalog registry |
| `uirapuru_record.ports.receiver` | where frames come from | UDP, unix socket |
| `uirapuru_control.ports.launcher` | how a subprocess is started | local, ssh |
| `uirapuru_control.ports.state`, `telemetry`, `metrics` | run state, telemetry, metrics | files, AF_UNIX, HTTP |

## Not here

The SDHDF file format — its schema, reader, writer, validator — is a different
project:
[`BINGO-PB/BINGO_SDHDF`](https://github.com/BINGO-PB/BINGO_SDHDF). This
repository consumes it as a dependency and does not reimplement it.
