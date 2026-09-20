# Design considerations

Why the code is laid out the way it is. The decisions themselves are recorded
as ADRs under [`docs/adr/`](https://github.com/BINGO-PB/uirapuru/blob/main/docs/adr/0007-skarab-control.md);
this page is the overview and the map.

## Two planes

An observation separates a **control plane** (plan, schedule, configure,
launch, monitor) from a **data/acquisition plane** (emit the stream, receive
it, write products). The split is ADR-0007, and it is what allows the control
plane to be tested in loopback without a board.

```mermaid
flowchart TB
    OP["Operador / dashboard"] --> CLI["uirapuru_control"]
    CLI --> SCH["Scheduler + máquina de estados"]
    SCH --> LC["Launcher (local | ssh)"]
    SCH --> TM["Telemetria / métricas"]
    LC --> OR["uirapuru_orchestrator"]
    OR --> AC["uirapuru_acquire"]
    OR --> RC["uirapuru_record"]
    XC["uirapuru-skarab-control (py2.7)"] --> SK[("SKARAB")]
    SK -->|SPEAD| AC
    RC --> SDHDF[("Arquivo SDHDF")]
    RC --> CAT[("uirapuru_catalog")]
```

## Two stacks, one seam

The field toolchain is Python 2.7 because `casperfpga` — the only library that
speaks to the board — is Python 2.7 on the Peralex fork that supports this
firmware. That is a constraint, not a preference, so instead of porting it the
two stacks are joined at the smallest possible interface (see *The seam*
below), and only the part that must run on the acquisition machine stays in
the old runtime: the SKARAB layer of `uirapuru_acquire` plus the two modules it
shares with the receiver (`frame`, `ports`). ADR-0010 records this and
`tests/acquire/test_py27_syntax.py` enforces it (`AGENTS.md` §7 lists exactly
what is forbidden there).

## Layering

Hexagonal (ports & adapters), for every Python 3 project in this repository:

- `domain/` never imports from `adapters/`;
- `application/` depends only on `ports/`, which are `typing.Protocol`s;
- adapters are wired at a composition root (`factory.py`).

Enforced by `src/uirapuru_telescope/tests/control/unit/test_control_architecture.py`
and stated in `AGENTS.md` §1. The reason to pay for it: the field runtime, the
catalog backend and the SDHDF engine all change for reasons unrelated to the
use cases, and each must be replaceable at the seam without touching
configuration, plan parsing or the state machine.

## Scope of each project

| Project | Scope | Depends on |
|---|---|---|
| `BINGO_SDHDF` (separate repository) | the SDHDF **file format**: schema, read, write, validate | nothing of this repository |
| `uirapuru_catalog` | the **facility** inventory: sites, facilities, projects, people, runs, products, provenance | nothing of the applications |
| `uirapuru_telescope` (the four apps) | one observation: plan, launch, acquire, record | the engine and the catalog |

The rule is one-way on purpose (ADR-0011 §1): the engine must stay usable by
a different telescope, and the catalog must be usable by a different engine.

## The seam between the stacks

| Artifact | Shape | Why it is the seam |
|---|---|---|
| Payload | JSON or YAML, requested configuration | the scheduler builds it; the script validates and applies it (`defaults < payload < CLI`) |
| Result | one JSON object on stdout, log on stderr, exit `0/1/2` | machine-readable without inventing a protocol, and it distinguishes *invalid payload* from *hardware failure* |
| Session report | `data/sessao_<UTC>.json` | the operator's evidence and the PR's evidence are the same file |

The acquisition script deliberately **does not read data**: no BRAM read, no
local processing. The firmware emits the stream over 40GbE and a receiver
records it. Anything that needs the samples belongs on the receiving side,
which keeps the contract this small.

## Generated artifacts

| Artifact | Generator | Rule |
|---|---|---|
| `pipelines/yaml/<design>.yaml` | `make pipeline_doc` (from the `.fpg` + the design's Python script) | never hand-edit; it is the documented register interface of a design |
| `data/sessao_<UTC>.json` | `make session` | evidence, not source |
| `fpg/`, `slx/` | the toolflow (Vivado) | binaries, never rewritten by hand |

## Decisions

| ADR | Status | Decision |
|---|---|---|
| [ADR-0007](https://github.com/BINGO-PB/uirapuru/blob/main/docs/adr/0007-skarab-control.md) | accepted, delivered (phases 1–7 in loopback) | Skarab Control: the control plane of an observation |
| [ADR-0010](https://github.com/BINGO-PB/uirapuru/blob/main/docs/adr/0010-spead-acquisition-path.md) | accepted, delivered (F1–F8, loopback with the fake SKARAB) | acquisition over real SPEAD, and the Python 2.7 × 3 layering |
| [ADR-0011](https://github.com/BINGO-PB/uirapuru/blob/main/docs/adr/0011-catalog-data-model.md) | **proposed — awaiting review** | the catalog data model and the traceability of products |

## Open

- **Wiring.** The applications and the validated field path are not connected
  end to end yet: the seam exists and is exercised in loopback, but the
  scheduler does not yet drive `pipelines/python/uirapuru_decimation8_1k.py`
  on the board.
- **Hardware.** The mezzanine slot / ADC firmware mismatch of the current
  design, the final accumulation length, and `progska.so` portability between
  hosts are open. They are tracked in
  [`todo.md`](https://github.com/BINGO-PB/uirapuru/blob/main/todo.md), and the
  recovery procedures are in the [how-tos](../howtos/index.md).
