# Contributing to UIRAPURU

> Design decisions and mandatory quality standards (module docstring header,
> type-annotation policy, logging conventions, loop-variable naming, the
> Python 2.7 boundary) live in [AGENTS.md](AGENTS.md) — read it before opening
> a PR.

## Workflow

- Trunk-based development on `main`; short-lived branches
  (`feat/…`, `fix/…`, `docs/…`, `chore/…`).
- Commit messages follow
  [Conventional Commits](https://www.conventionalcommits.org/) and are written
  in English.
- Small commits, one concern each. When a change touches both code bases
  (field toolchain and applications), keep them in separate commits.
- Versioning follows [SemVer](https://semver.org/).
- Never rewrite `main`; board work lands through a branch, with the session
  report attached to the PR (see *Hardware work* below).

## Two development environments

### Field toolchain — Python 2.7 + `make`

This is the path that runs on the acquisition machine and drives the board.

```bash
make repositories        # clone the Peralex repositories into repositories/
make skarab_py27_venv    # Python 2.7 venv with casperfpga + progska
make help                # every target, grouped by concern
```

- These tools are **outside** the ruff/mypy/pre-commit gates on purpose (see
  the note at the top of `.pre-commit-config.yaml`). Validate them with
  `make pipeline_check` (no hardware) and the read-only modes
  (`make pipeline_stats`) before going near a real board.
- Python 2.7 sources must stay ASCII-pure and free of Python-3-only syntax —
  `AGENTS.md` §7 lists exactly what is forbidden and where.
- `progska.so` is built against the target machine's C library; do not copy
  the binary between machines. `make progska_portable` builds it against the
  conda-forge sysroot 2.17 (runs on any host with glibc ≥ 2.17) and installs
  it in the venv; `make progska_install` just rebuilds it on the local host.

### Applications — Python 3.11+

```bash
cd src/uirapuru_telescope && uv sync && pre-commit install
cd src/uirapuru_catalog  && uv sync
```

`src/uirapuru_telescope` is a uv workspace with the four applications under
`apps/`; `src/uirapuru_catalog` is a standalone project consumed by
`uirapuru_record`. Both are Python ≥ 3.11 and tested on 3.11–3.13 in CI.

`repositories/`, the venvs and the session reports are not versioned; `uv
sync` fetches everything else.

## Before opening a PR

- `ruff check .` and `ruff format --check .` pass, per project.
- `mypy` passes with each project's `pyproject.toml` configuration.
- `pytest` passes (add a test for every behaviour change; the acquisition path
  has unit, integration and E2E-simulate levels).
- `pre-commit run --all-files` passes.
- Every new module carries the docstring header of `AGENTS.md` §2, and public
  functions/classes have docstrings.

## Architecture rules

- `domain/` must not import from `adapters/`.
- `application/` (use cases) depends only on `ports/`, never on a concrete
  adapter.
- The SKARAB hardware stays behind a port: the Python 2.7 layer of
  `uirapuru_acquire` is the field adapter, and everything above it must be
  runnable with `--simulate`.
- Non-trivial decisions get an ADR under [`docs/adr/`](docs/adr/0007-skarab-control.md);
  the rationale of the current layout is there, not in this file.

## Hardware work

- Never change board state without a recorded session: `make session` writes
  `data/sessao_<UTC>.json` and that report is the evidence a PR is reviewed
  against.
- Register documentation is generated: `make pipeline_doc` writes
  `pipelines/yaml/<design>.yaml`. Do not hand-edit it, and do not leave
  generated scratch copies in `docs/`.
- The ADC firmware update and the recovery of a wedged board are risky
  procedures with a runbook under `docs/howtos/` — follow it, and update it in
  the same PR if it turns out to be wrong.

## Documentation

Documentation lives under [`docs/`](docs/index.md) and is built with
[mkdocs](https://www.mkdocs.org/).

```bash
make docs_build    # build ./site
make docs_serve    # local preview with live reload
```

Field/operations pages are written in Portuguese (they are runbooks for the
operator); everything else, and all code, is English.

## License

Contributions are accepted under the MIT license — see [LICENSE](LICENSE).
