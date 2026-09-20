# ADR-0007 — Skarab Control: control plane for Uirapuru observations

- **Status:** accepted — delivered (phases 1–7 of
  `docs/plans/skarab_control.md`, exercised in loopback)
- **Date:** 2026-09
- **Deciders:** BINGO collaboration software group (reviewer: LB)
- **Relates to:** [ADR-0001](https://github.com/BINGO-PB/BINGO_SDHDF/blob/main/docs/adr/0001-hexagonal-architecture.md),
  [ADR-0002](https://github.com/BINGO-PB/BINGO_SDHDF/blob/main/docs/adr/0002-dual-product-line-sdhdf-27.md),
  [ADR-0005](https://github.com/BINGO-PB/BINGO_SDHDF/blob/main/docs/adr/0005-acquisition-system.md) — e ao fluxo de controle em
  `Observations/Uirapuru_24h_31082026/skarab_control_flow.md`.

## Context

The control flow for a Uirapuru/BINGO observation (see
`Observations/Uirapuru_24h_31082026/skarab_control_flow.md`) separates two
planes:

- **Control plane** — Control Software, Scheduler, Configurator, Monitor and
  the Controller Server (operator/dashboard interface). This is the
  `uirapuru_control` package.
- **Data/acquisition plane** — Skarab Controller + Acquisition Software +
  Data Server, already implemented by `uirapuru_acquire` /
  `uirapuru_record` / `uirapuru_orchestrator` (ADR-0005/0006) and persisted
  as SDHDF (`bingo_sdhdf`) + catalog (`bingo_operations`).

The brief requires: a CLI app with TOML configuration; running the
acquisition on a machine on the LAN over SSH with a configuration payload;
a scheduler that owns the observation lifecycle and the SKARAB controller;
telemetry received by the control machine; and metrics/monitor started with
the scheduler.

## Decision

Implement `uirapuru_control` as a **new package inside the same
`bingo-sdhdf` distribution** (`src/uirapuru_control/`, console script
`uirapuru_control`), following the hexagonal architecture (ADR-0001): the
**domain** defines the lifecycle state machine and models; the
**application** layer implements the scheduler, metrics and payload
building depending only on **ports** (`typing.Protocol`); the composition
root lives at the package top level (`uirapuru_control/factory.py`), never
inside `application/` (the architecture test forbids that import).

The resolved decisions (D1–D6):

- **D1 — Package/CLI:** `uirapuru_control` CLI (`typer`) + Pydantic-validated
  TOML (`config.py`). Precedence `defaults < file < CLI`. Python floor of the
  whole distribution raised to **≥ 3.11** (native `tomllib`, CI 3.11–3.13).
- **D2 — Explicit integration with the Uirapuru apps:** the SKARAB
  controller/configurator and AS/Data-Server roles are **not**
  reimplemented — they run as subprocesses (`uirapuru_orchestrator`,
  `uirapuru_record`, `uirapuru_acquire`) behind `ProcessLauncherPort`.
- **D3 — Launcher with two modes** (`local`/`ssh`) behind the port; SSH uses
  the system `ssh` client (no new dependency). `check-remote`/`--dry-run`
  validate without running; `spawn` pushes the metadata JSON and starts the
  remote orchestrator under `nohup`, returning a `RemoteSshProcess` handle.
- **D4 — Metrics server started with the scheduler** (same composition root)
  using the standard library (`http.server.ThreadingHTTPServer`), serving
  `GET /status`, `/health` and the dashboard.
- **D5 — Telemetry over AF_UNIX datagrams** (same machine) using the
  existing app transports; `UnixTelemetrySource` decodes `TelemetrySample`.
- **D6 — CLI `typer` + TOML validated with Pydantic**, mirroring
  `bingo_operations`.

Operation/robustness (Fase 7) adds: `--daemon` (double-fork + PID file with
a single-instance guard), `SIGTERM`/`SIGINT` ordered shutdown (stop the AS,
then the HTTP server), AS supervision (restart with backoff up to
`max_restarts`, then `ERROR`), rotating file logging (ruff `G` rule), and
minimal state persistence (`JsonStateStore`) so `uirapuru_control status`
reports the last lifecycle and can **safely recover** an interrupted session
(`--abort`).

## Consequences

- The acquisition pipeline stays behind ports: hardware specifics
  (`casperfpga` py2.7, real SPEAD) are only wired in the field phase (Fase
  8b) via the SSH launcher, without touching the control-plane code.
- Loopback E2E (no hardware) is fully exercised in CI/tests
  (`tests/control/integration/test_e2e_simulate.py`): a `COMPLETED`
  observation produces a valid `bingo-1.0` SDHDF, a catalog entry, per-chunk
  history and monitor telemetry.
- The single source of observation configuration is `observation.toml`
  (parsed by `uirapuru_control.domain.plan`); `refs/observation_metadata.json`
  stays the SDHDF-shaped metadata template handed to the recorder.
- A dedicated CI job (`tests/control`) and the `mkdocs` build guard the
  package and its documentation (Fase 8).
