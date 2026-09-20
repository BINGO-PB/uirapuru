# uirapuru-catalog

Catalog of the Uirapuru telescope: **inventory, executions, products and
provenance**. It answers the questions the SDHDF file cannot answer by itself:

- which products came from which observation, and what is their content hash;
- which bitstream (`.fpg`), register map and control script produced a run;
- what configuration was actually written to the backend, and what the board
  reported;
- how a derived product (netCDF, calibration, manifest) traces back to the raw
  SDHDF file.

Design: [`docs/adr/0011-catalog-data-model.md`](../../docs/adr/0011-catalog-data-model.md)
(the model, the phases F1–F5 and the artifact → table mapping).

## Why it is not inside the SDHDF engine

The SDHDF file **format** is a cross-telescope contract owned by the engine; a
catalog is a *facility-scoped* inventory that changes with hardware. The
dependency rule (ADR-0011 §1) is one-way:

```
uirapuru_catalog  ->  (nothing of the telescope applications)
        ^
        |  consumed by
   uirapuru_record, bingo_sdhdf_catalog (presentation), the CLI
```

The engine never imports the catalog, so `bingo_sdhdf` stays a standalone
library.

## Environment

```bash
uv sync                                  # catalog + dev tools
export UIRAPURU_CATALOG_DB_URL=postgresql+psycopg://user:pass@host/uirapuru
uv run uirapuru-catalog db upgrade       # apply the Alembic migrations
uv run uirapuru-catalog db status        # connectivity, tables, columns, views
uv run pytest
```

Without a configured URL the CLI uses a local `catalog.db` SQLite file —
convenient for development, explicit for production. There is no fallback to a
previous variable name: the catalog starts with an empty database, so nothing
has to keep working across the move.

## Operator flow

```bash
# 1. inventory and identity
uirapuru-catalog add site --name Uirapuru --latitude -7.27 --longitude -36.83 \
    --elevation 550 --timezone America/Fortaleza
uirapuru-catalog add facility --name Uirapuru --site-id 1
uirapuru-catalog add project --code BS-001 --name "BINGO Survey"
uirapuru-catalog add person --full-name "Luciano Barosi" --email lbarosi@example.org
uirapuru-catalog add account --person-id 1 --username barosi --role admin

# 2. the design: which bitstream × registers × script, by content hash
uirapuru-catalog import design --name uirapuru_decimation8_1k --facility-id 1 \
    --doc pipelines/yaml/uirapuru_decimation8_1k_fix.yaml \
    --script pipelines/python/uirapuru_decimation8_1k.py \
    --config pipelines/yaml/uirapuru_decimation8_1k.config.yaml
uirapuru-catalog modes            # the modes and the hashes they bind
uirapuru-catalog artefacts        # the bitstreams, scripts and profiles
uirapuru-catalog inventory        # antennas, receivers, backends, hosts

# 3. the run: the plan is stored as a hashed snapshot, not as a path
uirapuru-catalog run open --name first_light --facility-id 1 \
    --plan observation.toml --observer-id 1
uirapuru-catalog run pass --run first_light --ordinal 1 --kind sky --source spead

# 3b. execution detail: what was programmed, what the session did, where it pointed
uirapuru-catalog run snapshot --run first_light --resolved resolved.json \
    --effective readback.json --profile uirapuru_decimation8_1k
uirapuru-catalog run report --run first_light --path data/sessao_20260920T164343Z.json
uirapuru-catalog run pointing --run first_light --pass 1 --source tracker \
    --utc 2026-09-20T21:05:00Z --ra 45.0 --dec -7.5
uirapuru-catalog run environment --run first_light --json environment.json --probe

# 4. close it: the products are hashed on registration
uirapuru-catalog run close --run first_light --product sdhdf:products/first_light.hdf \
    --host bingo-02 --calibration-mode ON

# 5. what the catalog claims must still be true
uirapuru-catalog verify            # exit 1 on a missing or changed file
                                  # (products *and* the artefacts of a mode)
uirapuru-catalog runs
uirapuru-catalog run show --run first_light
```

`verify` never rewrites a hash that disagrees with the file: a changed file is
*evidence*, and `--rehash` only fills hashes that were never recorded (a product
registered when its file was not reachable).

## Who writes to it

`uirapuru_record` (the recording client) records through the port
`uirapuru_record.ports.registrar.RunRegistrarPort`, implemented by
`uirapuru_record.adapters.catalog_registry.CatalogRunRegistrar`: one SDHDF file
is one run, every recording invocation appends a pass, and the file is
registered as a product with its SHA-256. Registration is on by default
(`--db-url` → `UIRAPURU_CATALOG_DB_URL` → `./catalog.db`, SQLite) and
`uirapuru-catalog verify` checks the result afterwards; a PostgreSQL catalog is
expected to be at the Alembic head (`db upgrade`) rather than bootstrapped by
the recorder (ADR-0011 §14).

The execution detail of F3 is *not* written by the control plane yet: until the
recorder is wired to it, the four tables are filled by the operator through
`run snapshot`, `run report`, `run pointing` and `run environment` — the schema
and the readers are what this phase delivers (ADR-0011 §16).

## Implemented so far

| Phase | Content | Status |
|---|---|---|
| **F1** | `site, facility, project, person, account, membership, observation_request, procedure, session_run, run_pass, product, product_lineage, pipeline_run, release, release_product` + the `obscore` view + `catalog verify` + the Alembic baseline | ✅ this delivery |
| **F1.5** | `uirapuru_record` records through this catalog (run, pass, hashed product) instead of the retired SQLModel one | ✅ this delivery |
| **F2** | hardware (`antenna, feed, receiver, backend, host`) and mode definitions (`firmware_image, register_map, control_software, config_profile, backend_mode`) + the importer for the generated `.fpg` YAML | ✅ this delivery |
| **F3** | execution detail (`runtime_snapshot, session_report, pointing, software_environment`) + the session-report/environment readers | ✅ this delivery |
| F4 | scientific provenance (`calibration`, lineage automation, releases/DOI) | ⬜ |

Migrations are already owned by Alembic (baseline `0001_f1`, which creates the
tables *and* the `obscore` view, then `0002_f2`/`0003_f2`/`0004_f3`); `db init`
remains for tests and throw-away databases, and `db status` compares **columns**,
not only table names, so schema drift is reported instead of hidden.

There is **no data to import**: the catalog is new and starts empty. The old
SQLModel model in `bingo_sdhdf_files` was never deployed, and the reference
examples are recreated against this schema rather than migrated (ADR-0011 §13).
