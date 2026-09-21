# ADR-0011 — Telescope catalog data model (traceability of scientific products)

- **Status:** proposed — awaiting review (2026-09-20)
- **Date:** 2026-09-20
- **Deciders:** Uirapuru/BINGO software group
- **Relates to:** [ADR-0004](https://github.com/BINGO-PB/BINGO_SDHDF/blob/main/docs/adr/0004-database-access-layer.md)
  (database access layer, engine side), ADR-0007, ADR-0010,
  [database-access guide](https://github.com/BINGO-PB/BINGO_SDHDF/blob/main/docs/user-guide/database-access.md),
  `docs/plans/` (project plans), `todo.md` (hardware inventory + session evidence).

## Context

The catalog sketch that lived in `bingo_sdhdf_files` (models
`project` / `users` / `observations` / `observation_users`, plus a
`products` TEXT column) was written before the hardware side existed. It is not
enough to guarantee the traceability of the scientific products of a radio
telescope, for three reasons:

1. **It loses provenance.** `ProductDraft` carries `kind`, `name`, `path`,
   `sha256` and `size_bytes`; the adapter stores only `kind:path` as text. The
   hash and the size computed by `bingo_sdhdf_files.application.run` are
   discarded, so a product cannot be verified, located or referenced by content.
2. **It has no hardware side.** A SKARAB observation is defined by a *triple* —
   bitstream (`.fpg`), register map (the YAML generated from the bitstream) and
   control script (`pipelines/python/*.py`) — plus the runtime configuration
   (`.config.yaml`) and what the board actually reported (`data/sessao_*.json`).
   None of that is representable today.
3. **It is owned by the wrong project.** The SDHDF file *format* is a
   cross-telescope contract; the inventory (site, antennas, receivers,
   backends, firmware) is site-specific. Keeping the catalog inside the engine
   distribution makes one project carry the vocabulary of the other.

Already available and reusable (this ADR builds on it, it does not replace it):

| Artifact | Provenance it already carries |
|---|---|
| `pipelines/yaml/<design>.yaml` | `file.sha256`/`md5`, `size_bytes`, `design.hw_sys`, `yellow_blocks`, `checksums.md5_bitstream`, `git.*`, `generated_at`, `registers{access,width,default}` |
| `observation.toml` | the *intent* of the session (plan): device profile, source, transport, observation series, mezzanine, channels |
| `<design>.config.yaml` | the *intended* backend configuration (ADC, DDC, decimation, SPEAD, registers) |
| `data/sessao_<UTC>.json` | the *actual* outcome (`exit_code`, `adc_configured`, `ddc_centre_freq_hz`, SPEAD destinations, `acc_cnt`, packets, rate, warnings) |
| SDHDF `configuration/controller_configuration` | control-side versions (host/OS/kernel/CPU/Python/GCC + `ACQUISITION_SOFTWARE_{NAME,VERSION,HASH}` + libraries) |
| SDHDF `metadata/history` | per-flush provenance inside the file |

## Decision

### 1. Ownership and dependency rule

- **SDHDF engine** (`bingo_sdhdf`) owns the *format* and the file's
  self-description. It never knows about a database.
- **Catalog** (this ADR) owns *inventory, people, executions and products*. It
  lives in the **UIRAPURU** repository, decoupled from the telescope
  applications.
- **Versioned artifacts** (`.fpg`, register YAML, config YAML, control script)
  are the *definition*: the catalog stores a reference **plus a content hash**,
  never a copy that can drift.
- Dependency direction: `catalog -> bingo_sdhdf` (to read metadata), never the
  reverse. Consumers (`uirapuru_record`, presentation) depend on the catalog,
  not on its storage.

**Fact-ownership rule.** No catalog column duplicates a fact that already lives
in the SDHDF file unless it is (a) a search key, or (b) an explicitly marked
**derived cache** anchored to the file hash and refreshable by
`catalog verify`. ALT/AZ and the file hash are stored in both places — the file
is authoritative, the catalog copy is cache (see §6).

### 2. Bounded contexts

```
A. FACILITY / INVENTORY      site, facility, antenna, feed, receiver, backend, host
B. MODE DEFINITIONS          firmware_image, register_map, control_software,
   (immutable, hashed)       config_profile, backend_mode, backend_mode_profile
C. PEOPLE & PLANNING         person, account, project, membership,
                             observation_request, procedure
D. EXECUTION                 session_run, run_pass, runtime_snapshot,
                             session_report, pointing, software_environment
E. PRODUCTS & PROVENANCE     product, product_location, product_lineage,
                             pipeline_run, pipeline_run_io, calibration,
                             release, release_product
```

Vocabulary disambiguation (the word "mode" is overloaded in `observation.toml`):

| TOML / artifact | Catalog |
|---|---|
| `[acquisition] device_profile = "uirapuru_decimation8_1k"` | `backend_mode` (firmware + register map + script) |
| `[acquisition] source = "bram"|"spead"` | `run_pass.source` (recorded per pass) |
| `[[observations]] mode = "sky"|"hot"` | `run_pass.kind` |
| `CALIBRATION_MODE` in the SDHDF file | `session_run.calibration_mode` + per-pass value |

### 3. Model — facility and inventory

```sql
CREATE TABLE site (
  site_id       serial PRIMARY KEY,
  name          text NOT NULL UNIQUE,
  latitude_deg  double precision NOT NULL,      -- +N, WGS84
  longitude_deg double precision NOT NULL,      -- +E
  elevation_m   double precision NOT NULL,
  timezone      text NOT NULL,                  -- IANA, e.g. 'America/Fortaleza'
  datum         text NOT NULL DEFAULT 'WGS84',
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE facility (
  facility_id serial PRIMARY KEY,
  site_id     int NOT NULL REFERENCES site(site_id) ON DELETE RESTRICT,
  name        text NOT NULL UNIQUE,             -- 'Uirapuru', 'BINGO'
  kind        text NOT NULL,                    -- telescope | array | outrigger
  description text,
  active      boolean NOT NULL DEFAULT true,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE antenna (
  antenna_id   serial PRIMARY KEY,
  facility_id  int NOT NULL REFERENCES facility(facility_id) ON DELETE CASCADE,
  name         text NOT NULL,                   -- 'UIRAPURU-3.2'
  mount_type   text,                            -- fixed (transit) | alt-az | equatorial
  aperture_m   double precision,
  feed_count   int,
  commissioned_at date, decommissioned_at date,
  notes        text,
  UNIQUE (facility_id, name)
);

CREATE TABLE feed (
  feed_id     serial PRIMARY KEY,
  antenna_id  int NOT NULL REFERENCES antenna(antenna_id) ON DELETE CASCADE,
  label       text NOT NULL,                    -- 'beam_0' / 'feed_03'
  position_x_m double precision, position_y_m double precision,
  active      boolean NOT NULL DEFAULT true,
  UNIQUE (antenna_id, label)
);

CREATE TABLE receiver (
  receiver_id  serial PRIMARY KEY,
  facility_id  int NOT NULL REFERENCES facility(facility_id) ON DELETE CASCADE,
  antenna_id   int REFERENCES antenna(antenna_id) ON DELETE SET NULL,
  name         text NOT NULL,                   -- 'UIRAPURU_REC_01'
  band_label   text,                            -- 'band_0'
  polarisation_type text,                       -- 'XRYR' | 'XXYY' | single
  n_feeds      int, n_polarisations int,
  tsys_k       double precision,
  diagram_path text, diagram_sha256 text,       -- DIAGRAM_FILE / DIAGRAM_HASH
  valid_from   timestamptz, valid_to timestamptz,
  UNIQUE (facility_id, name, valid_from)
);

CREATE TABLE backend (
  backend_id   serial PRIMARY KEY,
  facility_id  int NOT NULL REFERENCES facility(facility_id) ON DELETE CASCADE,
  name         text NOT NULL,                   -- 'skarab_01'
  model        text,                            -- Skarab | USRP | Callisto | SDR | Other
  serial       text,
  hw_platform  text,                            -- xc7vx690t
  adc_variant  text,                            -- 'adc' | 'ddc'
  connection_type text,                         -- 1GbE | 40GbE | serial | PCIe
  notes        text,
  UNIQUE (facility_id, name)
);

CREATE TABLE host (
  host_id      serial PRIMARY KEY,
  facility_id  int NOT NULL REFERENCES facility(facility_id) ON DELETE CASCADE,
  hostname     text NOT NULL,
  role         text NOT NULL,                   -- control | acquisition | storage | monitor
  ip_1gbe      text, ip_40gbe text, mac text, serial_device text,
  os           text, notes text,
  UNIQUE (hostname)
);
```

Indexes: `antenna(facility_id)`, `feed(antenna_id)`, `receiver(facility_id)`,
`backend(facility_id)`, `host(facility_id)`.

### 4. Model — mode definitions (FPG × register map × script)

```sql
CREATE TABLE firmware_image (
  firmware_id  serial PRIMARY KEY,
  name         text NOT NULL,                   -- design name inside the .fpg
  path         text NOT NULL,
  sha256       text NOT NULL UNIQUE,            -- content address
  md5          text, size_bytes bigint,
  interface_version int,
  hw_sys       text,                            -- 'SKARAB:xc7vx690t'
  yellow_blocks jsonb, checksums jsonb, design jsonb, git jsonb,
  register_doc_generated_at timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name, sha256)
);

CREATE TABLE register_map (            -- pipelines/yaml/<design>.yaml (generated)
  register_map_id serial PRIMARY KEY,
  firmware_id  int NOT NULL UNIQUE REFERENCES firmware_image(firmware_id) ON DELETE CASCADE,
  path         text NOT NULL, sha256 text NOT NULL,
  generator    text, generated_at timestamptz,
  register_count int, registers jsonb, constants jsonb, symbolic_values jsonb,
  python_script jsonb                           -- registers_missing_in_fpg / inconsistencies
);

CREATE TABLE control_software (        -- pipelines/python/*.py (py2.7 + casperfpga)
  software_id  serial PRIMARY KEY,
  name         text NOT NULL, path text NOT NULL, sha256 text NOT NULL,
  version      text, python_version text,       -- '2.7'
  contract     jsonb,                            -- the JSON stdout contract (--acquire/--stop/--stats)
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name, sha256)
);

CREATE TABLE config_profile (          -- <design>.config.yaml
  profile_id   serial PRIMARY KEY,
  name         text NOT NULL UNIQUE,            -- 'uirapuru_decimation8_1k'
  path         text NOT NULL, sha256 text NOT NULL,
  values       jsonb NOT NULL,                  -- skarab/fpg/adc/spead/registers
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE backend_mode (            -- replaces [acquisition] device_profile
  mode_id      serial PRIMARY KEY,
  facility_id  int NOT NULL REFERENCES facility(facility_id) ON DELETE CASCADE,
  name         text NOT NULL,                    -- 'uirapuru_decimation8_1k'
  firmware_id  int NOT NULL REFERENCES firmware_image(firmware_id) ON DELETE RESTRICT,
  register_map_id int NOT NULL REFERENCES register_map(register_map_id) ON DELETE RESTRICT,
  control_software_id int NOT NULL REFERENCES control_software(software_id) ON DELETE RESTRICT,
  backend_model text,                            -- which backend family it targets
  defaults     jsonb,                            -- acc_len, decimation, n_fft, integration, ddc
  description  text,
  UNIQUE (facility_id, name)
);

CREATE TABLE backend_mode_profile (
  mode_id     int NOT NULL REFERENCES backend_mode(mode_id) ON DELETE CASCADE,
  profile_id  int NOT NULL REFERENCES config_profile(profile_id) ON DELETE CASCADE,
  PRIMARY KEY (mode_id, profile_id)
);
```

A `backend_mode` is exactly the triple the operator must guarantee is coherent;
`catalog verify` checks that the three hashes recorded for a run are the ones
the mode declares (detects "someone edited the YAML/script after the fact").

### 5. Model — people and planning

```sql
CREATE TABLE person (                  -- scientific identity (authorship)
  person_id    serial PRIMARY KEY,
  full_name    text NOT NULL,
  email        text, orcid text, institution text, stage text,
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE account (                 -- access identity (OS user / GUI login)
  account_id   serial PRIMARY KEY,
  person_id    int NOT NULL REFERENCES person(person_id) ON DELETE RESTRICT,
  username     text NOT NULL UNIQUE,            -- login
  os_user      text UNIQUE,                     -- machine identity (authorize_machine)
  password_hash text,                           -- PBKDF2, never plain text
  role         text NOT NULL DEFAULT 'scientist',  -- operator|scientist|admin
  active       boolean NOT NULL DEFAULT true,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz
);

CREATE TABLE project (
  project_id   serial PRIMARY KEY,
  code         text NOT NULL UNIQUE,            -- maps to primary_header.PROJECT_ID ('BS-001')
  name         text NOT NULL,
  description  text, pi text, team text,
  active       boolean NOT NULL DEFAULT true,
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE membership (
  project_id  int NOT NULL REFERENCES project(project_id) ON DELETE CASCADE,
  person_id   int NOT NULL REFERENCES person(person_id) ON DELETE CASCADE,
  role        text,                             -- pi | co-i | operator | student
  PRIMARY KEY (project_id, person_id)
);

CREATE TABLE observation_request (     -- the approved plan (observation.toml snapshot)
  request_id   serial PRIMARY KEY,
  name         text NOT NULL UNIQUE,
  session_name text,
  description  text,                            -- the science goal, as written
  project_id   int REFERENCES project(project_id) ON DELETE SET NULL,
  requested_by int REFERENCES person(person_id) ON DELETE SET NULL,
  planned_start timestamptz, planned_end timestamptz,
  plan_path    text, plan_sha256 text NOT NULL,
  plan         jsonb NOT NULL,                  -- resolved snapshot, not a path
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE procedure (               -- the pipeline/procedure that processes data
  procedure_id serial PRIMARY KEY,
  name         text NOT NULL, version text NOT NULL,
  kind         text,                            -- calibration | imaging | export | qa
  repo_url     text, commit_sha text, container_digest text, entrypoint text,
  hash         text,
  description  text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name, version)
);
```

### 6. Model — execution

```sql
CREATE TABLE session_run (             -- one SDHDF file (session)
  run_id       serial PRIMARY KEY,
  name         text NOT NULL UNIQUE,
  session_name text,
  facility_id  int NOT NULL REFERENCES facility(facility_id) ON DELETE RESTRICT,
  backend_id   int REFERENCES backend(backend_id) ON DELETE SET NULL,
  mode_id      int REFERENCES backend_mode(mode_id) ON DELETE SET NULL,
  request_id   int REFERENCES observation_request(request_id) ON DELETE SET NULL,
  project_id   int REFERENCES project(project_id) ON DELETE SET NULL,
  observer_id  int REFERENCES person(person_id) ON DELETE SET NULL,
  operator_id  int REFERENCES account(account_id) ON DELETE SET NULL,
  utc_start    timestamptz, utc_end timestamptz,
  status       text NOT NULL DEFAULT 'planned', -- planned|running|completed|aborted|error
  calibration_mode text,                        -- final CALIBRATION_MODE of the file
  -- primary file: the product row is canonical, the columns are a convenience cache
  sdhdf_product_id int REFERENCES product(product_id) ON DELETE SET NULL,
  sdhdf_sha256 text, sdhdf_size_bytes bigint, sdhdf_path text,
  cache_verified_at timestamptz,
  timebase     jsonb,                           -- {timestamp_scale_hz, ref_clock_hz, sync_time, epoch}
  n_passes     int,
  notes        text,
  -- IVOA ObsCore subset (see §8)
  obs_id text, obs_collection text, obs_publisher_did text, target_name text,
  s_ra double precision, s_dec double precision, s_fov double precision,
  s_resolution double precision, t_min timestamptz, t_max timestamptz,
  t_exptime double precision, em_min double precision, em_max double precision,
  pol_states text, instrument_name text, facility_name text,
  access_url text, access_format text, access_estsize bigint,
  calib_level smallint NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE run_pass (                -- the [[observations]] series (sky/hot/warm/cold)
  pass_id      serial PRIMARY KEY,
  run_id       int NOT NULL REFERENCES session_run(run_id) ON DELETE CASCADE,
  ordinal      int NOT NULL,
  name         text NOT NULL,
  kind         text NOT NULL,                   -- sky | hot | warm | cold | noise
  utc_start    timestamptz, utc_end timestamptz, duration_s double precision,
  calibration_mode text,
  source       text,                            -- bram | spead
  stream_transport text,                        -- udp | unix
  decimation   int, integration int, n_fft int, n_channels int,
  description  text,
  UNIQUE (run_id, ordinal)
);

CREATE TABLE runtime_snapshot (        -- what was actually written to the board
  snapshot_id  serial PRIMARY KEY,
  run_id       int NOT NULL REFERENCES session_run(run_id) ON DELETE CASCADE,
  profile_id   int REFERENCES config_profile(profile_id) ON DELETE SET NULL,
  profile_sha256 text,
  resolved     jsonb NOT NULL,                  -- merged defaults < profile < CLI
  effective    jsonb,                           -- values read back from the board
  source       text NOT NULL,                   -- merged | device_readback
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE session_report (          -- normalised data/sessao_<UTC>.json
  report_id    serial PRIMARY KEY,
  run_id       int NOT NULL REFERENCES session_run(run_id) ON DELETE CASCADE,
  path         text, sha256 text,
  status       text, exit_code int, error text,
  adc_configured boolean, ddc_centre_freq_hz double precision,
  spead_dest_ip text, spead_dest_port int,
  acc_cnt_first bigint, acc_cnt_second bigint,
  packets bigint, rate_mb_s double precision,
  warnings     jsonb, raw jsonb,
  recorded_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE pointing (                -- plan, log or per-pass summary
  pointing_id  serial PRIMARY KEY,
  run_id       int NOT NULL REFERENCES session_run(run_id) ON DELETE CASCADE,
  pass_id      int REFERENCES run_pass(pass_id) ON DELETE CASCADE,
  feed_id      int REFERENCES feed(feed_id) ON DELETE SET NULL,
  utc          timestamptz, ra_deg double precision, dec_deg double precision,
  alt_deg double precision, az_deg double precision, epoch text,
  source       text NOT NULL,                   -- plan | tracker | file_cache
  anchor_sha256 text,                           -- file hash this cache was read from
  verified_at  timestamptz
);

CREATE TABLE software_environment (    -- control-side versions (cache of the file)
  env_id       serial PRIMARY KEY,
  run_id       int NOT NULL REFERENCES session_run(run_id) ON DELETE CASCADE,
  host         text, os text, kernel text, cpu text, python text, gcc text,
  hdf_version text, numpy_version text, astropy_version text,
  acquisition_software_id int REFERENCES control_software(software_id) ON DELETE SET NULL,
  acquisition_software_hash text,
  other_python jsonb, other_c jsonb,
  recorded_at  timestamptz NOT NULL DEFAULT now()
);
```

Indexes: `session_run(facility_id, utc_start DESC)`, `session_run(project_id)`,
`session_run(status)`, `run_pass(run_id)`, `pointing(run_id, utc)`,
`session_report(run_id)`, `runtime_snapshot(run_id)`.

> **Sizing note.** `pointing` must not become a 1 Hz series: for a 24 h
> drift scan that is ~86k rows per session. Store the *plan* plus periodic
> samples (default: one row per pass summary, or `every 10 s` for slews) and
> keep the time series in the file/host, not in the catalog.

### 7. Model — products and provenance

```sql
CREATE TABLE product (
  product_id   serial PRIMARY KEY,
  run_id       int NOT NULL REFERENCES session_run(run_id) ON DELETE CASCADE,
  kind         text NOT NULL,                   -- sdhdf | bitstream | diagram | netcdf | calibration | manifest
  name         text NOT NULL,
  path         text NOT NULL,
  sha256       text NOT NULL,                   -- content address (canonical)
  size_bytes   bigint,
  media        text, host text,
  sdhdf_class  text,                            -- astronomy_data | calibrator_data | ...
  calib_level  smallint NOT NULL DEFAULT 0,     -- 0 raw, 1 calibrated, 2 advanced, 3 published
  registered_by int REFERENCES account(account_id) ON DELETE SET NULL,
  registered_at timestamptz NOT NULL DEFAULT now(),
  deleted_at   timestamptz,
  UNIQUE (run_id, kind, path)
);
CREATE INDEX product_sha256_idx ON product (sha256);
CREATE INDEX product_kind_idx ON product (kind);
CREATE INDEX product_run_idx ON product (run_id);

CREATE TABLE product_location (        -- a product is immutable, its location is not
  product_id  int NOT NULL REFERENCES product(product_id) ON DELETE CASCADE,
  host        text NOT NULL, path text NOT NULL, media text,
  seen_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (product_id, host, path)
);

CREATE TABLE product_lineage (
  parent_product_id int NOT NULL REFERENCES product(product_id) ON DELETE CASCADE,
  child_product_id  int NOT NULL REFERENCES product(product_id) ON DELETE CASCADE,
  relation     text NOT NULL,                   -- derived_from | calibrated_with
  pipeline_run_id int,
  PRIMARY KEY (parent_product_id, child_product_id, relation)
);

CREATE TABLE pipeline_run (            -- the activity (W3C PROV)
  pipeline_run_id serial PRIMARY KEY,
  procedure_id int NOT NULL REFERENCES procedure(procedure_id) ON DELETE RESTRICT,
  run_id       int REFERENCES session_run(run_id) ON DELETE SET NULL,
  started_at   timestamptz, finished_at timestamptz,
  status       text, host text, parameters jsonb,
  log_path     text, log_sha256 text,
  created_by   int REFERENCES account(account_id) ON DELETE SET NULL
);

CREATE TABLE pipeline_run_io (
  pipeline_run_id int NOT NULL REFERENCES pipeline_run(pipeline_run_id) ON DELETE CASCADE,
  product_id  int NOT NULL REFERENCES product(product_id) ON DELETE CASCADE,
  direction   text NOT NULL,                    -- in | out
  PRIMARY KEY (pipeline_run_id, product_id, direction)
);

CREATE TABLE calibration (
  calibration_id serial PRIMARY KEY,
  kind         text NOT NULL,                   -- hot | warm | cold | noise_diode
  run_id       int NOT NULL REFERENCES session_run(run_id) ON DELETE CASCADE,
  pass_id      int REFERENCES run_pass(pass_id) ON DELETE SET NULL,
  product_id   int REFERENCES product(product_id) ON DELETE SET NULL,
  t_load_k     double precision, t_ambient_k double precision,
  valid_from   timestamptz, valid_to timestamptz,
  notes        text
);

CREATE TABLE release (                 -- a published set of products (DOI)
  release_id   serial PRIMARY KEY,
  name         text NOT NULL UNIQUE,
  description  text,
  manifest_sha256 text,
  doi          text,
  created_by   int REFERENCES person(person_id) ON DELETE SET NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz
);

CREATE TABLE release_product (
  release_id  int NOT NULL REFERENCES release(release_id) ON DELETE CASCADE,
  product_id  int NOT NULL REFERENCES product(product_id) ON DELETE CASCADE,
  PRIMARY KEY (release_id, product_id)
);
```

### 8. ObsCore view (interoperability)

`session_run` already carries the ObsCore subset, so the view is a rename
layer: `access_url` = `file://` path of the SDHDF product (or an `ivo://`
identifier), `access_format` = `application/x-hdf5`, `access_estsize` in kbyte,
`em_min`/`em_max` in **metres** (computed from `LOW_FREQUENCY`/`HIGH_FREQUENCY`:
λ = c/f), `s_fov` from the beam FWHM, `s_resolution` from the smallest
resolvable element, `pol_states` from `POLARISATION_TYPE`, `calib_level`
0–3. Served later as an ObsTAP/SIA service without touching the science data.

### 9. Artifact → table mapping

| Source (today) | Destination |
|---|---|
| `pipelines/yaml/<design>.yaml` → `firmware.*` | `firmware_image` (+ `register_map`) |
| same → `registers` / `constants` / `symbolic_values` / `python_script` | `register_map.*` (jsonb) |
| `pipelines/fpg/<design>.fpg` (content) | `firmware_image.sha256`, `product(kind='bitstream')` |
| `pipelines/python/<script>.py` | `control_software` (+ `product(kind='script')`) |
| `pipelines/yaml/<design>.config.yaml` | `config_profile` |
| `[acquisition] device_profile` (TOML) | `backend_mode.name` |
| `[acquisition] device` (TOML) | `backend.name` (the board the run used) |
| `[acquisition] source/stream_transport/spead_host/port` | `run_pass.source`, `run_pass.stream_transport`, `runtime_snapshot.resolved` |
| `[[observations]]` series (TOML) | `run_pass` (+ `procedure`-less `session_run.n_passes`) |
| `[[observations.channels]]`, `mezzanine` | `runtime_snapshot.resolved` (+ `session_run` ObsCore `em_min/em_max`) |
| `[metadata]` groups (TOML) | SDHDF file (authoritative) → `session_run` cache (project/observer/telescope/receiver/band) |
| `data/sessao_<UTC>.json` | `session_report` |
| SDHDF `primary_header` | `session_run` (obs_id, target, t_min/t_max, calib_level, pol_states) |
| SDHDF `configuration/controller_configuration` | `software_environment` (cache) |
| SDHDF `beam_parameters.ALT/AZ` | `pointing` (cache, `source='file_cache'`, `anchor_sha256`) |
| SDHDF file itself | `product(kind='sdhdf')` — canonical hash |

### 10. Migration

There is **no data to migrate**. The SQLModel catalog that lived in
`bingo_sdhdf_files` was never deployed — it was an early sketch, its model is
superseded by this ADR, and no observation was ever registered through it. The
catalog therefore starts **empty**, and the reference examples (the observation
plans, the 24 h snapshot, the metadata templates) are **recreated against this
schema** instead of being imported. That removes an entire class of transitional
machinery: no compatibility views, no back-fill script, no dual-model period.

| Phase | Content | Why in this order |
|---|---|---|
| **F1** ✅ | `site, facility, project, person, account, membership, observation_request, procedure, session_run, run_pass, product, product_location, product_lineage, pipeline_run, pipeline_run_io, release, release_product`, the ObsCore view, `catalog verify`, and the Alembic baseline that owns the schema | Answers "which products came from which run, and does the file still hash the same?"; Alembic and the column-level `db status` come with it, because retrofitting them later is what leaves a schema drifting |
| **F2** ✅ | `antenna, feed, receiver, backend, host` + `firmware_image, register_map, control_software, config_profile, backend_mode, backend_mode_profile` + the importer for the generated `.fpg` YAML (§15) | Binds FPG ↔ registers ↔ control script, so "which bitstream produced this run" is answerable by hash |
| **F3** | `runtime_snapshot, session_report, pointing, software_environment` | What actually ran (resolved configuration, session report, pointing), not what was intended |
| **F4** | `calibration`, automatic lineage, releases/DOI, netCDF lineage | Scientific provenance of derived products |

### 11. Consequences

- `bingo_sdhdf_files` (engine repo) keeps the **file service** (create / close /
  hash / history / init-observation) and drops its catalog: `adapters/postgres/*`,
  the `db`/`users` CLI commands and the `ports/registry.py` module they were
  built on all leave the project. The file service still works without any
  catalog, so the engine stays standalone — the *recorder* is the part that needs
  one, and it declares the port itself (`uirapuru_record.ports.registrar`).
- `uirapuru_record` wires the catalog in (see §14): a direct dependency on the
  sibling project `uirapuru_catalog` and an adapter that resolves the inventory
  and calls the port. Recording is registered **by default** (`--no-register`
  opts out): a run without a catalog row cannot be traced back to its file.
- The catalog is **facility-scoped**: BINGO becomes a second `facility` row set,
  not a second database.
- The GUI (`bingo_sdhdf_catalog`) must not turn the engine repo into a consumer
  of UIRAPURU. Options, in order of preference: (a) move the GUI next to the
  catalog; (b) keep it as an HTTP client of the catalog service; (c) accept a
  cross-repo dependency (not recommended).
- `account.role` replaces `CatalogSettings.admins` (env kept as bootstrap
  fallback for the first admin).

### 12. Open items

1. `procedure` vs a full DAG: today the phases are `raw -> calibrated -> netCDF`;
   a workflow engine is out of scope, `pipeline_run` + `pipeline_run_io` is the
   minimal activity record.
2. Pointing granularity (see the sizing note) — decide the sampling policy
   per `run_pass.kind`.
3. Whether `product(kind='script')` should exist (the control script as a
   product of the run) or only as `control_software` referenced by the mode.
4. Retention/immutability of `runtime_snapshot.effective` when the board does
   not support read-back (today the design is read back from the loaded FPG).
5. Data-release policy: DOI/DataCite metadata and the manifest format.

## 13. Implemented in F1 (2026-09-20)

Delivered as the standalone project `src/uirapuru_catalog/` (dist
`uirapuru-catalog`, CLI `uirapuru-catalog`), with a suite of 27 tests green on
SQLite and PostgreSQL, `ruff`/`mypy --strict` clean.

**No legacy import** (decision of 2026-09-20): the previous catalog was never
deployed, so the schema is created from scratch by the Alembic baseline, there
is no compatibility view and no back-fill script, and the reference examples are
recreated against this model. Consequently the deprecated
`BINGO_SDHDF_FILES_DB_URL` fallback was **not** carried over: `--db-url`, then
`UIRAPURU_CATALOG_DB_URL`, then a local `catalog.db`.

Deviations from the DDL above, all deliberate:

| Deviation | Why |
|---|---|
| **No `session_run.sdhdf_product_id` FK** | It would make `session_run <-> product` circular, and a circular DDL cannot be created on SQLite (the dev/test backend). The canonical row is `product(run_id, kind='sdhdf')`; the run keeps `sdhdf_*` cache columns, and `register_product`/`set_product_hash`/`close_run` keep them in sync. |
| **ObsCore stored minimally** | `obs_id` is the run name and `t_min`/`t_max` are `utc_start`/`utc_end`, so only the genuinely new facts are columns; the `obscore` view projects the rest (`obs_publisher_did` is derived from the name). |
| **`adapters/sql/` instead of `adapters/postgres/`** | SQLite is a first-class backend (dev, tests, a field laptop); naming it `postgres` was already misleading in the previous catalog. |
| **`site` separate from `facility`** | A facility is an instrument installed at a site; BINGO and Uirapuru are facilities, and only the site carries the geographic parameters. |
| **`db init` kept next to Alembic** | `create_all` remains convenient for tests and a throw-away database; production uses `db upgrade` (the baseline revision creates the tables *and* the view). |
| **`verify` never overwrites a mismatch** | A different hash is evidence of drift, not noise: only hashes that were never recorded are filled (`--rehash`). |

Also implemented beyond the F1 minimum: `product_location` (a product is
immutable, its location is not), `product_lineage` + `pipeline_run` +
`pipeline_run_io` (the provenance edge and the activity that created it),
`release`/`release_product`, and the `account.role` that will replace the
catalog GUI's `admins` configuration.

Still open from §12: pointing sampling (F3), `runtime_snapshot` and
`session_report` (F3), automatic lineage and DOI/manifest (F4), and the
retirement of the superseded SQLModel catalog inside `bingo_sdhdf_files` (now
dead weight: no data, and no consumer — the recorder is wired, see §14).

## 14. The recorder is wired (F1.5, 2026-09-20)

`uirapuru_record` no longer talks to `bingo_sdhdf_files`; it records through
`uirapuru_catalog`:

| Piece | Where | Why there |
|---|---|---|
| `RunRegistrarPort` | `uirapuru_record/ports/registrar.py` | the sink is an adapter of the recorder, so the seam is the recorder's own port: `start_run`, `start_pass`, `finish_run` — named after what the recorder does with the *file* |
| `CatalogRunRegistrar` | `uirapuru_record/adapters/catalog_registry.py` | resolves the inventory once per process and calls the catalog; `CatalogSettings` is the `[catalog]` TOML section |
| `SinkResult` | `uirapuru_record/ports/sink.py` | the outcome of `close()` (frames, valid, registered, run id) belongs to the port, not to the adapter that happens to implement it |

Decisions taken while wiring:

- **Authorship, not access.** `--observer` becomes a `person` (who took the
data); the recorder never creates an `account`. Access is provisioned by an
operator (`uirapuru-catalog add account`), so a recording process cannot mint
its own roles.
- **The schema is created on SQLite only.** `create_schema` is tri-state
(`None` = auto): a PostgreSQL URL is expected to be at the Alembic head, so a
production catalog cannot silently diverge from the migrations.
- **A pass is a pass of its run.** The sink appends a `run_pass` (kind from
`--calibration-mode`, `source` from the acquisition mode, transport from
`--transport`); passes never open a second run, because they never touch a
second file.
- **A calibration append is forced, and the products merge.** `open_run` and
`add_pass` gained the explicit `force` that `close_run` already had. The run
keeps the **session start** recorded by the first pass (an appended excursion
must not move it), while the hash of the appended file replaces the previous
one — so `catalog verify` reports the change instead of holding a stale product.
- **Registration by default.** `--db-url` → `UIRAPURU_CATALOG_DB_URL` →
`./catalog.db`; `--no-register` is the explicit way out. The control plane keeps
forwarding `--db-url` to the orchestrator and the recorder untouched.
- **A catalog failure never costs the recording.** The registration runs after
the file is written and valid, and it is wrapped: a failure is reported
(`SinkResult.registration_error`, a loud stderr line) instead of raised, so a
database outage cannot lose a finished session — and the operator sees that the
run is *not* traceable instead of assuming it is.

Verified by `tests/record/` on SQLite and by the control-plane E2E with the
catalog on real PostgreSQL (`tests/control/integration/test_e2e_simulate.py`,
`-m postgres`).

## 15. Implemented in F2 (2026-09-20)

The hardware side of the installation and the mode definitions, plus the importer
that fills them from the artefacts the SKARAB toolchain already generates.
Delivered on top of §14 in three commits:

| Commit | Content |
|---|---|
| `5171f34` | `antenna`, `feed`, `receiver`, `backend`, `host` — `catalog add …`, `catalog inventory`, Alembic `0002_f2` |
| `60d5b5c` | `firmware_image`, `register_map`, `control_software`, `config_profile`, `backend_mode`, `backend_mode_profile` — the importer, `catalog import …`, `add mode`, `artefacts`, `modes`, Alembic `0003_f2` |
| the F2c commit | the run ↔ mode link (`session_run.backend_id`/`mode_id`), the recorder wiring (`--backend`, `--mode` resolved from the plan's `device_profile`) and `verify` checking the artefacts a mode declares |

One half of that wiring was missing until the `first_run` MVP exercised it: the
recorder resolved `--backend` by name, but nothing in the chain forwarded it, so
the run reached `backend_mode` and never `backend` — a silent hole, because a
name that is never sent cannot be missed in the database. `[acquisition] device`
is now carried through `ObservationRequest`/`AcquisitionSpec` to the recorder
(`75748c2`). The plan snapshot (`observation_request`) still enters only through
`catalog run open --plan`, and `runtime_snapshot` is phase **F3**.

Decisions worth keeping, in the order they mattered:

- **The artefact is its content.** `firmware_image.sha256` is unique: the same
  hash is the same artefact, and a recompiled design is a *new revision* instead
  of an overwritten row. Everything that identifies an artefact inside a mode is
  a hash — which is also why the CLI accepts a hash *or* a name everywhere.
- **The register map belongs to the bitstream** (`UNIQUE(firmware_id)`), so
  `define_backend_mode` resolves it from the firmware instead of trusting a
  second hash the caller could pass inconsistently: an incoherent mode cannot be
  assembled in the first place.
- **A derived artefact is refreshed, an immutable one is not.** Re-importing a
  register map replaces it (a better generator must be able to improve the
  documentation) and a configuration profile is keyed by name; the *run-level*
  truth of what a session used is `runtime_snapshot.profile_sha256` (F3).
- **The importer recomputes the bitstream hash** whenever the `.fpg` is
  reachable, and refuses a document that no longer matches it. Offline import is
  allowed, but it says so (`bitstream_checked=False`) instead of pretending.
- **Nothing is recorded that the file does not say**: the interpreter comes from
  the script's shebang and the accepted options from its own `add_argument`
  calls.
- **Inventory registration completes, it never overwrites**: a second `add`
  fills the empty columns and leaves the recorded facts alone. A receiver is
  versioned through a `valid_from` that is never NULL, because a NULL inside a
  unique key is distinct on both backends and would silently allow duplicates.
- **A wrong mode name costs the link, never the recording or its row**: the
  recorder resolves `backend`/`mode` when the run is registered, and an
  unregistered name is a warning (the run is recorded without the link) rather
  than a failure, because losing the catalog row would lose exactly the
  traceability the catalog exists for (§14 keeps the harder rule: a *catalog*
  failure is reported, and the file is never lost either).
- **`verify` covers the mode too**: for every run that has one, the bitstream,
  register map, control script and profiles it declares are hashed again, so a
  YAML edited after the session is reported as `MISMATCH` instead of quietly
  becoming the truth.

Two `alembic --autogenerate` defects were hit again and are documented in the
migrations themselves: the JSONB variant renders `Text()` unqualified, and a
batch-created foreign key on `session_run` cannot name the F1 constraints — that
link is a plain `ALTER TABLE ... ADD COLUMN ... REFERENCES` instead, which SQLite
accepts as long as the column is nullable.

Still open (unchanged from §12): pointing sampling and `runtime_snapshot` (F3),
`calibration`, automatic lineage and DOI/manifest (F4), and the retirement of the
superseded SQLModel catalog inside `bingo_sdhdf_files`.


## 16. Implemented in F3 — execution detail (2026-09-20)

What F1 deliberately left out: what was programmed on the board, what the session
actually did, where it pointed and on what software it ran. Four tables and the
readers that fill them, plus Alembic `0004_f3` and the `catalog run …` verbs:

| Table | Question it answers |
|---|---|
| `runtime_snapshot` | which configuration was *written* to the board, and what the board *read back* |
| `session_report` | what the session reported (exit code, error, ADC state, packets, rate) |
| `pointing` | where the telescope pointed, per pass |
| `software_environment` | kernel, python, numpy, HDF5, compiler, acquisition software |

Decisions worth keeping:

- **The intent and the readback are different facts, and both are kept.**
  `runtime_snapshot.resolved` is the decision (defaults < profile < CLI) and
  `effective` is the board's own answer, recorded with `source =
  device_readback`. Keeping them apart makes "we asked for X and the board shows
  Y" — the classic register that silently did not take — *representable* instead
  of invisible. When the board cannot be read back the run simply has no
  `effective` snapshot, which is a visible absence, not an assumed equality.
- **The profile hash is taken from the profile row**, not from the caller's
  memory of it: the snapshot points at `config_profile`, and
  `runtime_snapshot.profile_sha256` is the immutable truth of what that session
  used (profiles themselves are edited in place — §15). An unknown profile name
  is refused, because a snapshot that names a profile nobody imported is a
  promise the catalog cannot keep.
- **Pointing is per pass, not a series.** A 24 h drift scan at 1 Hz would be
  ~86k rows per session (§6 sizing note), so the catalog stores the *plan* of a
  pass, occasional tracker samples and file caches — `source` says which — and
  leaves the series in the file. `ordinal` is resolved to `pass_id` at insert
  time: pointing always names the pass it belongs to, or it is refused.
- **A failed session is the interesting one.** The reader of
  `data/sessao_<UTC>.json` is deliberately tolerant: a missing or null block
  yields empty columns instead of an exception, so `status = atencao` with
  `acquisition.status = parse_error` is *recordable* — which is the whole point
  of recording reports. The typed columns (exit code, error, ADC state, SPEAD
  destination, the `acc_cnt` pair, packets, rate) answer the questions the
  catalog asks; the entire normalised document stays in `raw`, so the
  normalisation stays revisable. Only an unreadable file or a non-object
  document is an error.
  The rate arrives as `"56.7 MB/s"` and is stored as the number: the unit
  travels with the value in the report, and a column that cannot be compared
  numerically would be useless.
- **The environment links the software by *revision*, not by name.** The
  document's `(name, hash)` is resolved to a `control_software` row when both
  match, then by hash alone, then by name (the newest revision) — and the version
  string is recorded either way: what ran is a fact of the run, what can be
  inspected from the catalog is a bonus. An unregistered script therefore costs
  the link, never the row (§15 keeps the same rule for modes).
- **`--probe` is a convenience with a caveat.** `local_environment()` reports the
  process that runs the command, which is only the control host when the operator
  is on it; the control host's own document always wins over the probe. The
  honest alternative — reading a kernel version from a different machine — is not
  offered.

Two more `alembic --autogenerate` defects, documented in `0004_f3`:

1. the JSONB variant renders `astext_type=Text()` with `Text` unqualified — it
   must be `sa.Text()` (again, §15);
2. autogenerate *again* proposes dropping and recreating the foreign keys of
   `session_run` (`backend_id`, `mode_id`). This is a **false positive**: those
   constraints exist (revision `0003_f2` added them inline with `ALTER TABLE …
   ADD COLUMN … REFERENCES`, which SQLite requires and which Alembic's SQLite
   reflection does not match against the metadata), and the rendered
   `drop_constraint(None)` / `create_foreign_key(None)` pair cannot be executed.
   The block is removed in the migration and the note is repeated there, so the
   next autogenerate removes it again instead of re-inventing it.

**Not in F3, on purpose: the wiring.** Nothing in this phase writes these rows
from the control plane. The catalog side is complete and the contracts are
unchanged, so the recorder can start recording the environment and the session
report in a later step without a schema move — the deliberate silence is the
same one §14 ended, and it is the only reason this phase is shippable now.

## 17. An observation can stay open between sessions (2026-09-21)

A `hot`/`cold` calibration is not taken at the same time as the sky: the receiver
is touched between the parts, and no single recording covers the observation. §14
already let a calibration *append* to the session file, but only by re-opening a
run that the sky pass had closed — so between the parts the catalog said
`completed` about an observation that was still going, and the next session got
in through the explicit `--append`/`force` and nothing else.

`close_run` gained `leave_open`, and `uirapuru-record` gained ``--leave-open``:

| It does | It does not |
|---|---|
| record the products (merged) and the file hash of the part that stopped | close the run: it stays `running`, with `utc_end`/`t_exptime` **cleared** so no reader picks up a stale end |
| leave the run open for the next part to append its pass | move the session start, which belongs to the first pass |
| keep the `sdhdf_*` cache columns following the file | touch `calibration_mode`: each part carries its kind on its own pass |

Decisions worth keeping:

- **The state between the parts is a fact, not a placeholder.** `SdhdfRecordSink._guard_existing_file`
  already reads `utc_end is None` to tell the file that is *resumed* from the one
  that would be *overwritten* — so the open run is what lets the second part in
  without an explicit `--append`, and a run that claims `completed` too early is
  not merely impolite but blocking.
- **The file hash is evidence the moment the file exists.** Leaving the run open
  still registers the product and the cache columns: what is withheld is the
  *outcome*, never the traceability.
- **The catalog is type-checked by CI, the recorder is not.**
  (`.github/workflows/ci.yml` covers `uirapuru_control`, the `uirapuru_acquire`
  receiver and `uirapuru_acquire.py`.) The port's contract is held by
  `tests/record/`, which is why `leave_open` ships with a test on each side.
- **The parts are still driven by hand.** A manifest of parts that stops and
  resumes with `--resume` is the next step; this section is only what the parts
  need from the catalog and the file.
