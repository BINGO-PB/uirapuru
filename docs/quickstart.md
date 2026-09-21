# Quick start

## On the board (field toolchain)

Installation first ([Installation](installation.md)), and the board reachable
on the control plane. Read-only steps are marked — start with them.

```bash
make skarab_versions HOST=192.168.10.254      # read-only: identity + the 8 version fields
make pipeline_doc                             # .fpg -> pipelines/yaml/<design>.yaml
make pipeline_check                           # validate the payload, no hardware
make pipeline_stats ARGS="--skarab 10.10.20.101"   # read-only: links, running design, counters
make pipeline_run    ARGS="--skarab 10.10.20.101"  # configure the board and enunciate the stream
```

`pipeline_run` does **not** read data. It programs the bitstream (unless
`upload: false`), configures the ADCs, synchronizes the UTC counters to the
PPS, writes the SPEAD destination, applies the runtime registers and pulses,
and checks that the accumulation counter advances.

### The whole session in one command

```bash
make session
```

That synchronizes this workspace to the receiver host, starts the UDP monitor
on the destination the design uses, runs the acquisition, and writes the two
results into one report: `data/sessao_<UTC>.json`. The variables it reads
(`SESSION_SKARAB`, `SESSION_RX`, `SESSION_PY2`, `SESSION_FPG`, `SESSION_MON`)
are documented in [`makefile/Make targets`](howtos/makefile-targets.md).

What a good session looks like: the ADCs configured, `acc_cnt` advancing,
packets arriving at the monitor with a non-zero rate, and no `warnings` in the
report. The field evidence of the reference session is in
[Sessão de aquisição](howtos/acquisition-session.md).

### Stopping

```bash
make pipeline_stop ARGS="--skarab 10.10.20.101"
```

`--stop` disables the ADC data output and applies the payload's `stop` section.
It never reprograms the FPGA. To recover a board that answers nothing, follow
the [serial console](howtos/serial-console.md) recovery ladder.

## Without hardware (applications)

```bash
cd src/uirapuru_telescope
uv sync
uv run pytest
uv run uirapuru_control --help
uv run uirapuru_control run --plan examples/observation.toml --dry-run
```

The acquisition chain can be exercised end to end with a simulated board
(`uirapuru-acquire --simulate`), which is how the tests cover the path. The
first run of the whole stack — plan, board, SPEAD, SDHDF and the catalog rows —
is the
[`first_run` runbook](https://github.com/BINGO-PB/uirapuru/blob/main/observations/first_run/README.md):

```bash
uv run uirapuru_control skarab session \
    --plan ../../observations/first_run/observation.toml --simulate
```

`session` needs the catalog (the recording is registered by default); the
runbook bootstraps the database and registers the board and the mode first.
The same session as a guided walkthrough -- plan, board pre-flight, the file,
the plots and the catalog queries -- is
[`notebooks/00_observation.ipynb`](https://github.com/BINGO-PB/uirapuru/blob/main/src/uirapuru_telescope/notebooks/00_observation.ipynb).

```bash
cd src/uirapuru_catalog
uv run uirapuru-catalog db upgrade     # schema
uv run uirapuru-catalog db status      # what is there
```

## Reading a session report

`data/sessao_<UTC>.json` is the artifact a change is reviewed against. It
carries the board identity, the firmware in use, the ADC settings, the SPEAD
destinations, the registers applied and skipped, the stream check
(`stream.checked`, `stream.first`, `stream.second`, `stream.running`), the
monitor summary, and the warnings.

The same JSON shape is what the acquisition script prints on stdout, so a
scheduler can consume one or the other without a second contract — see
[API](api/index.md).
