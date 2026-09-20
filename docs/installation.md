# Installation

Two environments, installed independently. Install the one you need — they do
not share a Python interpreter and must not.

## Prerequisites

| | Needed for | Notes |
|---|---|---|
| `make`, `bash` | field toolchain | every field entry point is a make target |
| Python 2.7 + `conda`/`mamba` | field toolchain | Ubuntu 24.04 has no `python2.7` in apt; the Makefile bootstraps a Python 2.7 seed with conda-forge |
| `gcc`, `libpython2.7-dev` | `progska` + `casperfpga` | the C extension is compiled during the install |
| `sudo` | instrument network | installing the DHCP server and the NAT rules |
| Python 3.11+ and [`uv`](https://docs.astral.sh/uv/) | applications | the two workspaces under `src/` |
| a SKARAB on the control plane | field work | plus a 40GbE interface for the data plane |

## Field toolchain

```bash
make repositories        # clone the Peralex repositories into repositories/
make skarab_py27_venv    # Python 2.7 venv with casperfpga + progska
make casperfpga27_verify # import check + progska binary present
```

`repositories/` is not versioned: it is fetched from the Peralex clones
(`casperfpga`, `mlib_devel`, `skarab_yb_docs`). They are separate works with
their own licenses — `casperfpga` is GPL-2.0.

Variables worth knowing (they are also printed by `make help`):

| Variable | Effect |
|---|---|
| `FORCE=1` | rebuild the venv from scratch |
| `WITH_REQUIREMENTS=0` | install only the minimum needed to import `casperfpga` |
| `PY27_PYTHON=<path>` | use an existing Python 2.7 instead of creating the seed |
| `CONDA_BIN=<path>` | the conda/mamba used to create the Python 2.7 seed |

### Known pitfalls of the Python 2.7 environment

These cost time once; they are worth reading before a rebuild.

- **`easy_install` fails resolving new packages.** With `virtualenv
  --no-download` the bundled pip/setuptools are old (19.2.3 / 41.2.0) and
  `setup_requires` breaks on packages that no longer ship a `setup.py`. Let it
  download pip 20.3.4 / setuptools 44.1.1 instead.
- **Install `katversion` first.** Projects with
  `setup_requires=['katversion']` (`casperfpga`, `katcp`) otherwise fail
  intermittently during `easy_install`.
- **`python setup.py install` alone leaves a zipped egg** and can shadow a
  previous pip install. The Makefile uses `setup.py build` +
  `install --single-version-externally-managed --record`, which installs flat.
- **Always pass `PREFIX`** when installing `progska`
  (`make progska_install` does): the upstream default is `/usr/local`, which
  installs into the system instead of the venv.
- **`progska.so` is built against the host C library.** Copying it between
  machines fails with a GLIBC version error: build it with
  `make progska_portable` (against the conda-forge sysroot 2.17, so it runs on
  any host with glibc ≥ 2.17) or rebuild it on the target host — see
  [Make targets](howtos/makefile-targets.md#progska).

## Instrument network

The instrument LAN (`192.168.10.0/24`) is served by the machine that runs the
field toolchain: a dedicated DHCP server for the boards, and NAT so a board can
reach the campus network. The installation needs `sudo`:

```bash
make net_check       # validate the configuration without root
make net_install     # install and enable DHCP + NAT (asks for the sudo password)
make net_status      # state of the DHCP/NAT services
make net_leases      # who holds an address
```

Boards are given fixed reservations by MAC (the SKARAB is a DHCP client), so
its addresses survive reboots. See
[Instrument network](howtos/instrument-network.md) for the topology, the
reservations and the troubleshooting.

## Applications

```bash
cd src/uirapuru_telescope && uv sync && pre-commit install
cd src/uirapuru_catalog  && uv sync
```

`src/uirapuru_telescope` is a uv workspace with the four applications under
`apps/`. `src/uirapuru_catalog` is a standalone project consumed by
`uirapuru_record`.

`uirapuru_record` consumes the SDHDF engine (`bingo-sdhdf`,
`bingo-sdhdf-files`) as **git dependencies of a private repository**: add a
read-only deploy key (the CI workflow documents where), or point
`[tool.uv.sources]` at a local checkout of `BINGO_SDHDF` and re-run
`uv lock`. The catalog itself has no private dependency.

The catalog is told which database to use, in this order: the `--db-url`
option, the `UIRAPURU_CATALOG_DB_URL` environment variable, and finally a local
`catalog.db` SQLite file — convenient for development, explicit for production.
There is deliberately no fallback to any older variable name.

```bash
export UIRAPURU_CATALOG_DB_URL=postgresql+psycopg://user:pass@host/uirapuru
uv run uirapuru-catalog db upgrade     # apply the Alembic migrations
uv run uirapuru-catalog db status      # connectivity, tables, columns, views
```

## Documentation

```bash
make docs_build   # build ./site (creates venvs/docs on the first run)
make docs_serve   # local preview with live reload
```

The docs environment is a plain `venv` under `venvs/docs`, driven by
`docs/requirements.txt`.
