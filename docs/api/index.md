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

## Catalog CLI

```bash
uirapuru-catalog --help
```

| Group | Commands | What |
|---|---|---|
| `db` | `init`, `status`, `upgrade` | schema lifecycle: provision, inspect, apply the Alembic migrations |
| `add` | `site`, `facility`, `project`, `person`, `account` | the inventory: who, where and under which project an observation happens |
| `run` | `open`, `pass`, `close`, `show` | the lifecycle of an execution; the plan is stored as a **hashed snapshot**, not as a path |
| — | `runs`, `products` | listings |
| — | `verify` | check the hashes of the registered products |

The database is taken from `--db-url`, then `UIRAPURU_CATALOG_DB_URL`, then a
local `catalog.db`. See [Installation](../installation.md).

## Control CLI

```bash
uirapuru_control run --plan observation.toml [--dry-run]
uirapuru_control status
uirapuru_control check-remote
```

`observation.toml` is the single source of truth of a run (session,
acquisition decisions, control-plane runtime, observation series and SDHDF
metadata); see [Control plane](../howtos/control-plane-quickstart.md).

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
