# AGENTS.md — Design Decisions & Quality Standards

This file is the authoritative reference for how code is written and reviewed
in **UIRAPURU**. It applies to human contributors and to any AI coding agent
working in this repository. For the phased roadmap and the architecture
rationale, see [docs/plans/](docs/plans/) and the decision records under
[docs/adr/](docs/adr/0007-skarab-control.md).

The repository holds two code bases with different runtimes — the **field
toolchain** (Python 2.7, `make`) and the **telescope applications** (Python
3.11+). Rules below state which side they apply to.

## 1. Architecture decisions

- **Hexagonal (ports & adapters), for the applications.** In
  `src/uirapuru_telescope/apps/*/src/` and `src/uirapuru_catalog/src/`:
  `domain/` never imports from `adapters/`; `application/` (use cases) depends
  only on `ports/` (`typing.Protocol` interfaces), never on a concrete
  adapter. The layers are wired at a composition root (`factory.py`).
- **The engine is not here.** The SDHDF file format is owned by the standalone
  [`BINGO_SDHDF`](https://github.com/BINGO-PB/BINGO_SDHDF) repository and
  consumed as a dependency; do not reimplement schema or I/O in this repo.
- **One-way catalog dependency.** `uirapuru_catalog` may be depended upon by
  the applications; it depends on none of them (ADR-0011 §1). The catalog is
  facility-scoped; the SDHDF engine stays telescope-agnostic.
- **The field toolchain is layered by concern, not by package.** `mk/*.mk`
  fragments own the entry points (one per concern), `scripts/` owns the
  hardware tools, `pipelines/<design>/` owns one firmware design each
  (`slx/`, `fpg/`, `python/`, `yaml/`). A new capability goes into the
  fragment that already owns its concern, not into the root `Makefile`.
- **Hardware access sits behind a port.** The Python 2.7 SKARAB layer of
  `uirapuru_acquire` is an adapter; everything above it must be exercisable
  with `--simulate`/fakes, with no board attached.
- **Pydantic models are `frozen=True`** for configuration and schema/meta-model
  types — they represent an immutable contract, not mutable runtime state.

## 2. Module docstring header

Every Python module starts with a docstring that states its own repo-relative
path (first line), a brief description, and the collaboration marker lines,
in this exact shape:

```python
"""src/uirapuru_catalog/src/uirapuru_catalog/config.py

Where the catalog is told which database to use.

# BINGO Collaboration
# @BINGO-PB
"""
```

Rules:
- Line 1 of the docstring is the file path relative to the repository root,
  using forward slashes.
- Followed by a blank line, then one or more lines of plain-language
  description.
- Ends with a blank line, then exactly `# BINGO Collaboration` and
  `# @BINGO-PB` as the final two lines, in that order.
- Enforced automatically by the `check-module-header` pre-commit hook
  (`tools/check_module_header.py`) over
  `src/uirapuru_telescope/**/*.py` and `src/uirapuru_catalog/**/*.py`.
  Alembic revisions (`migrations/versions/`) are excluded: they carry the
  generated layout (message + revision id), not this header.
- The field toolchain (`scripts/`, `pipelines/python/`, `net/`) is out of
  scope of this rule: those files are Python 2.7 sources and follow PEP 8,
  not the package conventions.

## 3. Type annotations

- Annotate all function/method signatures and public attributes.
- Use **builtin primitive and standard-library data types**, not typing
  aliases: `list[str]`, `dict[str, int]`, `tuple[str, ...]`, `str | None` —
  never `typing.List`, `typing.Dict`, `typing.Optional`, `typing.Union`.
- `from __future__ import annotations` at the top of every module keeps this
  syntax valid regardless of the minimum supported Python version.
- Prefer precise domain/Pydantic types over `Any`; `Any` is only acceptable
  at genuine I/O boundaries (e.g. parsing a raw device response).
- Not applicable to the Python 2.7 boundary (§7) — annotations are a syntax
  error there.

## 4. Logging

- Never build a log message with an f-string (or `.format()`/`%`)
  inline inside the logging call. Assign the message to a variable first,
  then pass the variable:

```python
# Correct
msg = "Loaded schema version %r from %s" % (version, path)
logger.info(msg)

# Incorrect — flagged by ruff (G004)
logger.info("Loaded schema version %r from %s" % (version, path))
```

- This is enforced by the `G` (`flake8-logging-format`) ruff rule set.
- The same rule applies to the Python 2.7 sources (where an f-string is also
  a syntax error, §7): compose the message with `%` or `.format()` into a
  variable, then log the variable.

## 5. Loop variables

- Name an intentionally unused loop variable `_` (or `_name` if a
  descriptive-but-unused name aids readability):

```python
for _ in range(retries):
    ...

for _key, value in mapping.items():
    accumulate(value)
```

- Ruff/mypy do not flag `_`-prefixed names as unused, so this convention is
  self-enforcing under `F841`.

## 6. Quality control tooling

- **Lint/format:** `ruff check .` and `ruff format --check .` (per-project
  `pyproject.toml` → `[tool.ruff]`), including the `G` logging-format rules.
- **Types:** `mypy` with each project's `pyproject.toml` configuration.
- **Tests:** `pytest` (`src/uirapuru_telescope/tests/`,
  `src/uirapuru_catalog/tests/`).
- **Git hooks:** run `pre-commit install` once after cloning. Hooks
  (`.pre-commit-config.yaml`) run on every commit:
  - `ruff` (lint + format) on `src/uirapuru_telescope` and
    `src/uirapuru_catalog`
  - `mypy` on the same two projects
  - `trailing-whitespace`, `end-of-file-fixer`, `check-yaml`,
    `check-added-large-files`, `detect-private-key`
  - `check-module-header` (local hook, §2 above)
- CI (`.github/workflows/ci.yml`) re-runs lint, type-check and tests on every
  push/PR, plus the module-header check, as a backstop for anyone who skips
  local hooks.
- **The field toolchain is deliberately outside these gates** (see the note at
  the top of `.pre-commit-config.yaml`): it is validated by
  `make pipeline_check`, `scripts/inpe_verify.py` and the `--dry-run`/`--stats`
  modes against the real board, not by ruff/mypy.

## 7. Python 2.7 boundary

The acquisition machine runs the SKARAB layer from a conda Python 2.7
environment, while the receiver runs on Python 3. The code that executes on
both sides must stay in the **common subset**.

- **Scope:** `src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/`
  plus `frame.py` and `ports.py`, which the SKARAB layer shares with the
  Python 3 receiver. Guarded by `tests/acquire/test_py27_syntax.py`.
- **Forbidden in that scope:** f-strings, return-type annotations,
  keyword-only arguments, `from __future__ import annotations`, the walrus
  operator (`:=`), `yield from`, `@dataclass`. The guard holds the list; add
  new constructs to it rather than loosening the rule.
- **The control scripts are Python 2.7 too:** `pipelines/python/*.py` and the
  Python 2 tools in `scripts/` (`skarab_read_versions.py`, `inpe_verify.py`,
  `inpe_run_tolerant.py`, `skarab_diff_probe.py`). A missing encoding line is
  fatal there, so **their source stays pure ASCII**; the Makefile guard
  `check_py2_encoding` restores the PEP 263 line if a formatter strips it, but
  the convention is to not need it.
- Writing text in Python 2: never `open(path, "w", encoding="utf-8")` (the
  builtin does not take `encoding`); write bytes explicitly
  (`open(path, "wb")` + `.encode("utf-8")`).
- `scripts/udp_flow_monitor.py` is Python 3 and runs on the receiver host.

## 8. Generated artifacts and hardware safety

- **Never hand-edit generated or binary artifacts.** This covers
  `pipelines/yaml/*.yaml` (regenerate with `make pipeline_doc`), the `fpg/`
  bitstreams and `slx/` models, `data/sessao_*.json` (written by
  `make session`), and the HDF5/SDHDF products.
- **Register documentation has one home:** `pipelines/yaml/<design>.yaml`.
  Do not generate scratch copies into `docs/`.
- **Board state changes are recorded.** A session that configures the board,
  reprograms it, or changes the ADC firmware must leave a report
  (`make session` → `data/sessao_<UTC>.json`) and, when it belongs to an
  observation, an entry under `observations/<observation>/`.
- **Risky procedures are runbooks first.** The firmware update and the
  recovery ladder of a wedged board are documented under `docs/howtos/`; a
  change to those procedures changes the runbook in the same PR.
- **Never commit secrets, leases or credentials** (`.env`, database URLs with
  passwords, SSH keys). The catalog takes its DSN from the environment
  (`UIRAPURU_CATALOG_DB_URL`), never from a versioned file.

## 9. Repository layout and language conventions

- **Code, identifiers and commit messages are English** (Conventional
  Commits, see `CONTRIBUTING.md`).
- **Field/operations documentation and planning notes are Portuguese** — they
  are written for the operator on site and for the collaboration's own
  records. New pages under `docs/howtos/` follow the language of the runbook
  they document.
- **File names are English slugs**, whatever the language of the content: they
  become URLs in the rendered documentation (`docs/howtos/serial-console.md`,
  not `docs/howtos/Console_serial_SKARAB.md`). Sections are `docs/`: an entry
  per section (`index`, `installation`, `quickstart`), plus `howtos/`, `api/`,
  `design/`, `adr/` and `plans/`. The MkDocs `nav` in `mkdocs.yml` lists every
  page — a new page is not published until it is added there.
- `src/` holds the Python 3 projects (one directory per distribution);
  `mk/` + `scripts/` + `pipelines/` + `net/` are the field toolchain;
  `observations/` is the observation record; `notebooks/` holds the guided
  walkthroughs (they drive the console scripts of
  `src/uirapuru_telescope/.venv`); `docs/` is the documentation.
- A new `mk/` fragment must declare its own `.PHONY` targets and document
  every target with a `## ` comment on the target line — that is what
  `make help` prints.
