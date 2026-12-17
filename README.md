# UIRAPURU

[![CI](https://github.com/BINGO-PB/uirapuru/actions/workflows/ci.yml/badge.svg)](https://github.com/BINGO-PB/uirapuru/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)

Software for the **Uirapuru** radio telescope (BINGO-PB): the field toolchain
that drives the SKARAB/CASPER backend, and the telescope applications that
plan, acquire and record an observation.

> Full documentation lives under [`docs/`](docs/index.md).

## Two stacks, one telescope

The repository holds both the **validated field toolchain** (what runs on the
board today, Python 2.7 + `casperfpga`) and the **telescope applications**
(the destination: SQLModel/Alembic catalog, hexagonal Python 3 apps, SDHDF
products). They meet at a narrow, explicit seam — the JSON result contract of
the acquisition script and the session reports — so the migration can proceed
without stalling field work.

```mermaid
flowchart LR
    subgraph field["Field toolchain (Python 2.7)"]
        MK["make + mk/*.mk"] --> PIPE["pipelines/&lt;design&gt;/python"]
        PIPE -->|"configura e enuncia"| SKARAB[("SKARAB<br/>ADC4x3G")]
        MON["scripts/udp_flow_monitor.py"] -->|"recebe SPEAD"| NET[("40GbE")]
        SKARAB -->|"SPEAD"| NET
        SESS["make session"] --> MK
        SESS --> DATA["data/sessao_&lt;UTC&gt;.json"]
    end

    subgraph apps["Telescope applications (Python 3.11+)"]
        CTRL["uirapuru_control<br/>scheduler + telemetria"] --> ORQ["uirapuru_orchestrator"]
        ORQ --> ACQ["uirapuru_acquire"]
        ORQ --> REC["uirapuru_record<br/>→ SDHDF"]
        REC --> CAT[("uirapuru_catalog<br/>PostgreSQL")]
    end

    DATA -.->|"contrato JSON / relatório"| REC
    ACQ -.->|"camada py2.7 (campo)"| SKARAB
```

## Repository map

| Where | What | Runtime |
|---|---|---|
| `Makefile`, `mk/` | field entry points — one fragment per concern (`net`, `venv`, `pipeline`, `session`, `docs`, `clean`) | make + Bash |
| `scripts/` | field tools: SKARAB versions, `.fpg` register documentation, UDP monitor, board verification | Python 2.7 and 3 |
| `pipelines/` | one directory per firmware design: `slx/` model, `fpg/` bitstream, `python/` control and acquisition script, `yaml/` generated register documentation | Python 2.7 |
| `net/` | DHCP + NAT for the instrument LAN (`192.168.10.0/24`) | dnsmasq + nftables |
| `src/uirapuru_telescope/` | the four observation applications — `control`, `acquire`, `record`, `orchestrator` (uv workspace) | Python ≥ 3.11 |
| `src/uirapuru_catalog/` | facility catalog: inventory, runs, products and provenance | Python ≥ 3.11 |
| `observations/` | one directory per observation: request, metadata, specification | — |
| `notebooks/` | the guided walkthroughs — `00_observation.ipynb` (a whole session) and `01_E2E_BINGO_SDHDF.ipynb` (the fake-SKARAB E2E) | Jupyter + Python ≥ 3.11 |
| `data/` | session reports written by `make session` (not versioned) | — |
| `repositories/` | the Peralex clones (`casperfpga`, `mlib_devel`, `skarab_yb_docs`), fetched on demand (not versioned) | — |
| `docs/` | documentation, rendered with MkDocs | — |

## Quick start

### The board (field toolchain)

Needs a SKARAB reachable on the control plane and, for the data plane, a host
with a 40GbE interface on the same network as the board.

```bash
make repositories        # clone the Peralex repositories into repositories/
make skarab_py27_venv    # Python 2.7 venv with casperfpga + progska
make skarab_versions HOST=192.168.10.254   # read and document the board
make pipeline_doc        # .fpg bitstream -> pipelines/yaml/<design>.yaml
make pipeline_check      # validate the payload without touching the board
make pipeline_run        # configure the board and emit the SPEAD stream
make session             # monitor + acquisition + data/sessao_<UTC>.json
```

`make help` lists every target, including the DHCP/NAT targets of
`make net_*` (the instrument LAN is served by this machine).

### The applications

```bash
cd src/uirapuru_telescope && uv sync && uv run pytest
uv run uirapuru_control --help

cd src/uirapuru_catalog && uv sync && uv run uirapuru-catalog db status
```

The applications can be exercised end to end without hardware
(`uirapuru_acquire --simulate`); the field runtime of the SKARAB layer stays
in the Python 2.7 + Python 3 common subset (see `AGENTS.md` §7).

## Documentation

- [Introduction](docs/index.md) — what the telescope is, and how the two
  stacks fit together.
- [Installation](docs/installation.md) — the field environment and the
  Python 3 workspaces.
- [Quick start](docs/quickstart.md) — first observation, end to end.
- [How-tos](docs/howtos/index.md) — SKARAB control, the serial console, the
  instrument network, the UDP stream test, the ADC firmware update, make
  targets.
- [API](docs/api/index.md) — the public surfaces of the catalog and the
  applications.
- [Design considerations](docs/design/index.md) — architecture, and the
  decision records under [`docs/adr/`](docs/adr/0007-skarab-control.md).

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the workflow and the quality
gates, and [`AGENTS.md`](AGENTS.md) for the design and coding standards
(module headers, type annotations, logging, the Python 2.7 boundary).

## License

MIT — see [`LICENSE`](LICENSE), which also scopes the third-party material
this repository uses, adapts or ships (the Peralex-derived acquisition script,
the external clones under `repositories/`, the vendor manuals under
`assets/docs/`).
