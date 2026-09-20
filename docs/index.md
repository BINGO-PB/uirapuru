# Introduction

**Uirapuru** is the radio telescope of the **BINGO** collaboration in Paraíba,
Brazil (the catalog registers the site as `Uirapuru`, −7.27° / −36.83°, 550 m,
`America/Fortaleza`). Observations run on a **SKARAB** (CASPER) backend: a
Virtex-7 board with ADC4x3G mezzanines that digitizes the signal and emits a
spectrometer output as a **SPEAD** stream over 40GbE.

This repository is the software that operates it. It has three jobs:

1. **configure** — decide what must be written to the board for a given design:
   firmware, ADCs, clock, accumulation, stream destination;
2. **acquire** — enunciate the data path, receive the stream, and turn it into
   products (SDHDF files);
3. **record** — keep the trace: which bitstream, which register map, which
   configuration was actually applied, which products came out, and their
   hashes.

## Two stacks

The repository holds both the toolchain that works on the board today and the
applications that are the destination of the migration. They are kept apart on
purpose, because their runtimes are incompatible (Python 2.7 versus 3.11+).

```mermaid
flowchart LR
    subgraph field["Field toolchain — Python 2.7"]
        MK["make + mk/*.mk"] --> PIPE["pipelines/&lt;design&gt;/python"]
        PIPE -->|"configura e enuncia"| SKARAB[("SKARAB<br/>ADC4x3G")]
        SKARAB -->|"SPEAD / 40GbE"| MON["scripts/udp_flow_monitor.py"]
    end

    subgraph apps["Applications — Python 3.11+"]
        CTRL["uirapuru_control<br/>scheduler + telemetria"] --> ORQ["uirapuru_orchestrator"]
        ORQ --> ACQ["uirapuru_acquire"]
        ORQ --> REC["uirapuru_record<br/>→ SDHDF"]
        REC --> CAT[("uirapuru_catalog<br/>PostgreSQL")]
    end

    PIPE -.->|"payload + resultado JSON"| CTRL
    ACQ -.->|"camada py2.7 (o adaptador de campo)"| SKARAB
```

| | Field toolchain | Applications |
|---|---|---|
| Where | `Makefile`, `mk/`, `scripts/`, `net/`, `pipelines/` | `src/uirapuru_telescope/`, `src/uirapuru_catalog/` |
| Runtime | Python 2.7 + `casperfpga` | Python 3.11+ |
| Entry point | `make <target>` | console scripts (`uirapuru_control`, `uirapuru-acquire`, …) |
| Validated | on the real board | by tests, with `--simulate` |
| Quality gates | `make pipeline_check`, `--dry-run`, board verification | ruff, mypy, pytest, pre-commit |

## The seam

The two halves meet at two explicit artifacts, so field work does not have to
wait for the migration:

| Artifact | Produced by | Consumed by |
|---|---|---|
| **Payload** (JSON or YAML): the requested configuration | the control routine / scheduler | the acquisition script, which validates and applies it (precedence: defaults < payload < CLI) |
| **Result contract**: one JSON object on stdout | the acquisition script | the control routine (exit codes: `0` ok, `1` execution failure, `2` invalid payload) |
| **Session report** `data/sessao_<UTC>.json` | `make session` | the operator, the record, the PR evidence |

The acquisition script does **not** read data: no BRAM read, no local
processing. The firmware emits the stream; the receiver records it. That is
what keeps the contract small enough to be the seam.

## Where things are

| Path | What |
|---|---|
| `Makefile`, `mk/` | field entry points, one fragment per concern (`net`, `venv`, `pipeline`, `session`, `docs`, `clean`) |
| `scripts/` | field tools: board versions, register documentation, UDP monitor, verification |
| `pipelines/` | one directory per firmware design (`slx/`, `fpg/`, `python/`, `yaml/`) |
| `net/` | DHCP + NAT for the instrument LAN (`192.168.10.0/24`) |
| `src/uirapuru_telescope/` | the four observation applications (uv workspace) |
| `src/uirapuru_catalog/` | the facility catalog: inventory, runs, products, provenance |
| `observations/` | the record of an observation: request, metadata, specification |
| `docs/` | this documentation |

## State of the work

- **Validated on hardware** (2026-09-20): ADC configured through the DDC, the
  accumulation counter advancing, **SPEAD v4** arriving at the receiver host,
  a full automated session in one command (`make session`), and a reference
  acquisition from the INPE recipe at ~60 MB/s. The evidence is in
  [`Sessão de aquisição`](howtos/acquisition-session.md).
- **Open on the hardware side**: the mezzanine slot / ADC firmware mismatch of
  the current design, the final value of the accumulation length, and the
  `progska.so` portability between hosts. These are tracked in
  [`todo.md`](https://github.com/BINGO-PB/uirapuru/blob/main/todo.md).
- **Applications**: testable end to end without hardware, with the SKARAB layer
  behind a port; the wiring to the validated field path is the current
  migration work (see [Design considerations](design/index.md)).

## Next

- [Installation](installation.md) — set up either side.
- [Quick start](quickstart.md) — one observation, end to end.
- [How-tos](howtos/index.md) — the runbooks.
- [API](api/index.md) — the public surfaces.
- [Design considerations](design/index.md) — architecture and decisions.
