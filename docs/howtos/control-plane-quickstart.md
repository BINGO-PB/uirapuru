# Uirapuru control — quickstart (control plane)

`uirapuru_control` is the **control plane** of a Uirapuru/BINGO observation
(see [ADR-0007](../adr/0007-skarab-control.md)): it owns the scheduler,
the SKARAB configuration step, the telemetry/monitor and the launch of the
acquisition software. It does **not** reimplement the acquisition plane —
`uirapuru_acquire`, `uirapuru_record` and `uirapuru_orchestrator` run as
subprocesses (locally or over SSH) behind ports.

```mermaid
flowchart LR
    OP[Operador / Dashboard] --> CLI[uirapuru_control CLI]
    CLI --> SCH[Scheduler]
    SCH --> LC[Launcher local/ssh]
    SCH --> TM[Telemetria AF_UNIX]
    TM --> MON[Métricas HTTP /status]
    LC --> OR[uirapuru_orchestrator]
    OR --> RC[uirapuru_record -> SDHDF]
    OR --> AC[uirapuru_acquire --simulate | hardware]
    RC --> CAT[Catálogo uirapuru_catalog]
```

## Install / entry point

The package ships in the `bingo-sdhdf` distribution:

```bash
pip install -e ".[dev]"
uirapuru_control --help
uirapuru_control run --plan examples/observation.toml --dry-run
```

## One configuration file

`observation.toml` is the **single source of truth** of a run: the session, the
acquisition decisions, the control-plane runtime, the observation series and the
SDHDF metadata. It is parsed by `uirapuru_control.domain.plan`, and the settings
the control application consumes *are* its
`control`/`scheduler`/`launcher`/`metrics`/`telemetry` sections — there is no
second file to keep in sync (`run`, `status` and `check-remote` all take
`--plan`).

The hardware is deliberately **not** in it. A device profile YAML — the same file
the SKARAB-side pipeline reads — lives on the acquisition machine next to the
field software, and the plan only names it (`[acquisition] device_profile`).
Board IPs, the FPG path, the register values and the ADC setup are written once,
there.

### Session, stream source and calibration mode

The plan carries the things that decide *what* is produced:

- `[session]` — `name` and optional `output_dir`. **One SDHDF file per
  session** (`<output_dir>/<name>.hdf`): every observation of the series
  appends to it, so a calibration pass and the sky pass that follows it land
  in the same file.
- `[acquisition] source` — `"bram"` (the controller pushes the frames itself)
  or `"spead"` (a true SPEAD-64-48 stream: the orchestrator then runs **three**
  children — controller → `uirapuru-acquire` receiver → recorder). In `spead`
  mode `spead_host`/`spead_port` say where the board must send (`dest_ip`/
  `dest_port`, written into the profile's `null` slots) and `stream_transport`
  picks the receiver → recorder transport (`"udp"`, the real one, or `"unix"`
  for a loopback socket).
- per-observation `mode` — `"sky"` fills `astronomy_data`; `"hot"`,
  `"warm"` and `"cold"` are calibrator loads: their spectra go to
  `calibrator_data` **in the same file**, `primary_header.CALIBRATION_MODE`
  becomes `ON` and the load name is written in the `metadata/history`. The
  registration on the catalog is forced (a session is one catalog row).

```toml
# --- observation plan (observation.toml) -------------------------------------
[session]
name = "uirapuru_first_light"
output_dir = "products"

[acquisition]
device_profile = "uirapuru_decimation8_1k"  # <device_profile>.config.yaml, on
                                            # the acquisition machine
source = "spead"            # "bram" | "spead"
spead_host = "10.0.7.20"    # dest_ip: the machine running uirapuru-acquire
spead_port = 9999           # dest_port: the UDP port the receiver binds
stream_transport = "udp"    # "udp" | "unix"
upload_fpg = true           # false drives the design already loaded

[[observations]]
id = "01"
name = "obs_01_sky"
duration_s = 120.0
mode = "sky"                # "sky" | "hot" | "warm" | "cold"

[[observations]]
id = "02"
name = "obs_02_hot"
duration_s = 60.0
mode = "hot"                # appended to the same SDHDF file
```

If the plan has no `[metadata]` block, a minimal SDHDF metadata template is
synthesized from the request; when the block is present it wins and is passed
through unchanged.

### Where the hardware is described

The acquisition machine reads a **device profile YAML** — the same file the
field pipeline uses — resolved as `<launcher.profile_dir>/<device_profile>.config.yaml`.
It holds the board IP(s), the FPG path and `upload`, the register values and the
ADC/capture setup; the SKARAB app logs what it got and applies it. The plan
never repeats those values, so there is only one place to edit when hardware
changes.

The one fact the profile leaves open is the **SPEAD destination**: it ships
`spead.registers.dest_ip`/`dest_port` as `null` slots, and the run fills them
from `[acquisition] spead_host`/`spead_port` (the machine running
`uirapuru-acquire` and the port it binds). They are written on the board as
registers, with the IPv4 address coerced to the integer the firmware expects.

```toml
# --- control-plane runtime (same file) ---------------------------------------
[control]
log_dir = "/var/log/uirapuru"          # rotating file logs
state_path = "/var/lib/uirapuru/control_state.json"  # persisted lifecycle
pid_file = "/tmp/uirapuru_control.pid" # daemon PID / single-instance guard

[scheduler]
poll_interval_s = 0.5
stop_timeout_s = 30.0
max_restarts = 3        # AS supervision: restart with backoff, then ERROR
restart_backoff_s = 5.0

[launcher]
kind = "local"          # "local": the SKARAB software runs here; "ssh": on host
host = ""               # set when kind = "ssh"
user = ""
identity_file = ""
remote_repo = ""
controller_software = "/opt/uirapuru_acquire/skarab/uirapuru_skarab_control.py"
profile_dir = "/opt/uirapuru/yaml"   # where <device_profile>.config.yaml lives
docker = false

[metrics]
host = "127.0.0.1"
port = 9100             # GET /status, /health, dashboard

[telemetry]
socket_path = "/tmp/uirapuru_control_telemetry.sock"
```

## Running an observation

```bash
# resolve/validate the plan (settings included) without running anything
uirapuru_control run --plan observation.toml --dry-run

# validate the SSH target (launcher.kind = "ssh")
uirapuru_control check-remote --plan observation.toml

# execute the plan (loopback: --simulate spawns uirapuru_orchestrator)
uirapuru_control run --plan observation.toml \
    --output-dir ./products --db-url sqlite:///catalog.db --simulate

# background daemon (double-fork + PID file; logs to control.log_dir)
uirapuru_control run --plan observation.toml --daemon
```

Each observation prints a JSON `ObservationResult`; a terminal
`ABORTED`/`ERROR` exits non-zero. `SIGTERM`/`SIGINT` triggers an **ordered
shutdown**: stop the acquisition (recorder finalizes the SDHDF + catalog),
stop the HTTP server, remove the PID file, exit 0.

## Status and safe recovery

Every lifecycle transition is persisted (best-effort) to `control.state_path`:

```bash
uirapuru_control status --plan observation.toml        # last lifecycle
uirapuru_control status --plan observation.toml --abort  # recover interrupted
```

- Terminal state (`completed`/`aborted`/`error`) → printed, exit 0.
- Interrupted state (e.g. `acquiring` left by a crash/SIGKILL) → reported
  with exit 1; `--abort` marks it `aborted` consistently. A new `run` also
  detects a stale interrupted session and aborts it before starting.

## What the control plane produces

- A valid **SDHDF** file (`bingo-1.0`) via `uirapuru_record`, with a
  `metadata/history` line per flushed chunk — one file per session, holding
  `astronomy_data` (sky) and `calibrator_data` (hot/warm/cold) together.
- A **catalog** entry (SQLite/PostgreSQL) registered when the file closes.
- Monitor telemetry at `GET http://<metrics.host>:<metrics.port>/status`.

Under `--simulate` the loopback chain also has a **fake SKARAB**: the
controller loads the bitstream on a simulated board and either pushes frames
itself (`source = "bram"`) or emits a real INAF **SPEAD-64-48** stream that
`uirapuru-acquire` decodes (`source = "spead"`). A complete worked example —
session, stream, file inspection, waterfall — is the notebook
`notebooks/01_E2E_BINGO_SDHDF.ipynb`.

Full lifecycle details and phase history: `docs/plans/skarab_control.md`
(phases 1–7) and the field runbook:
[Field validation (Uirapuru/SKARAB)](field-validation.md).
