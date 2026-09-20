"""src/uirapuru_catalog/src/uirapuru_catalog/adapters/sql/models.py

SQLModel tables of the telescope catalog (ADR-0011 §3–§7): inventory (`site`,
`facility`, `antenna`, `feed`, `receiver`, `backend`, `host`), mode definitions
(`firmware_image`, `register_map`, `control_software`, `config_profile`,
`backend_mode`, `backend_mode_profile`), people and planning (`person`,
`account`, `project`, `membership`, `observation_request`, `procedure`),
execution (`session_run`, `run_pass`, `runtime_snapshot`, `session_report`,
`pointing`, `software_environment`) and products/provenance (`product`,
`product_location`, `product_lineage`, `pipeline_run`, `pipeline_run_io`,
`release`, `release_product`).

Design notes worth keeping in mind while reading:

- **One fact, one owner.** Nothing here repeats a fact that lives in the SDHDF
  file, except the explicitly named *cache* columns of ``session_run``
  (``sdhdf_path``/``sdhdf_sha256``/``sdhdf_size_bytes``), which are anchored to
  the ``product`` row of kind ``sdhdf`` and re-checked by ``catalog verify``.
- **No table cycle.** ``session_run`` does *not* carry a foreign key to its
  primary product: that would make ``session_run <-> product`` circular, and a
  circular DDL cannot be created on SQLite (the dev/test backend). The canonical
  row is the product with ``kind = 'sdhdf'``; the run columns are the cache.
- **The ObsCore subset is column-wise minimal.** ``obs_id`` is the run name and
  ``t_min``/``t_max`` are ``utc_start``/``utc_end``; both are projected by the
  ``obscore`` view (``adapters/sql/views.py``) instead of being stored twice.
- **Time is timezone-aware** (``TIMESTAMP WITH TIME ZONE`` in PostgreSQL): the
  whole ecosystem speaks UTC, and a naive timestamp cannot be compared safely
  with a file's ``UTC_START``.
- **FKs are explicit about deletion** (``CASCADE`` for child facts, ``RESTRICT``
  for referenced inventory, ``SET NULL`` for optional attribution).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    DateTime,
    Float,
    Index,
    SmallInteger,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

# --------------------------------------------------------------------------- #
# Column helpers
# --------------------------------------------------------------------------- #


def _utcnow() -> datetime:
    """Return the current UTC time (aware)."""
    return datetime.now(UTC)


def _json_column(*, nullable: bool = True) -> Any:
    """A JSON column: ``JSONB`` on PostgreSQL, ``JSON`` elsewhere."""
    return Column(JSON().with_variant(JSONB, "postgresql"), nullable=nullable)


def _timestamp(nullable: bool = True) -> Any:
    """A timezone-aware timestamp column (``TIMESTAMP WITH TIME ZONE``)."""
    return Column(DateTime(timezone=True), nullable=nullable)


def _created_at_field() -> Any:
    """The ``created_at`` column shared by mutable rows."""
    return Field(
        default_factory=_utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


# --------------------------------------------------------------------------- #
# A. Facility / inventory (F1 subset)
# --------------------------------------------------------------------------- #


class Site(SQLModel, table=True):
    """Geographic parameters of an observing site."""

    __tablename__ = "site"

    site_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    latitude_deg: float = Field(sa_type=Float)
    longitude_deg: float = Field(sa_type=Float)
    elevation_m: float = Field(sa_type=Float)
    timezone: str
    datum: str = "WGS84"
    created_at: datetime = _created_at_field()


class Facility(SQLModel, table=True):
    """A telescope (or array) hosted at a site."""

    __tablename__ = "facility"

    facility_id: int | None = Field(default=None, primary_key=True)
    site_id: int = Field(foreign_key="site.site_id", ondelete="RESTRICT", index=True)
    name: str = Field(index=True, unique=True)
    kind: str = "telescope"
    description: str | None = None
    active: bool = True
    created_at: datetime = _created_at_field()


class Antenna(SQLModel, table=True):
    """A physical antenna (or horn) of a facility."""

    __tablename__ = "antenna"

    antenna_id: int | None = Field(default=None, primary_key=True)
    facility_id: int = Field(foreign_key="facility.facility_id", ondelete="CASCADE", index=True)
    name: str
    mount_type: str | None = None
    aperture_m: float | None = Field(default=None, sa_type=Float)
    feed_count: int | None = None
    commissioned_at: date | None = None
    decommissioned_at: date | None = None
    notes: str | None = None

    __table_args__ = (UniqueConstraint("facility_id", "name", name="uq_antenna_facility_name"),)


class Feed(SQLModel, table=True):
    """One feed of an antenna (``HORN_01``/``beam_0`` in the SDHDF metadata)."""

    __tablename__ = "feed"

    feed_id: int | None = Field(default=None, primary_key=True)
    antenna_id: int = Field(foreign_key="antenna.antenna_id", ondelete="CASCADE", index=True)
    label: str
    position_x_m: float | None = Field(default=None, sa_type=Float)
    position_y_m: float | None = Field(default=None, sa_type=Float)
    active: bool = True

    __table_args__ = (UniqueConstraint("antenna_id", "label", name="uq_feed_antenna_label"),)


class Receiver(SQLModel, table=True):
    """A receiver: the analogue chain between a feed and the backend.

    ``valid_from`` is what makes the row versionable (a receiver that is
    repaired or replaced gets a new row instead of an overwritten history), and
    it is never NULL so the unique constraint is actually enforceable — NULLs
    are distinct in both SQLite and PostgreSQL, so a nullable column in a
    unique key silently allows duplicates.
    """

    __tablename__ = "receiver"

    receiver_id: int | None = Field(default=None, primary_key=True)
    facility_id: int = Field(foreign_key="facility.facility_id", ondelete="CASCADE", index=True)
    antenna_id: int | None = Field(
        default=None, foreign_key="antenna.antenna_id", ondelete="SET NULL"
    )
    name: str = Field(index=True)
    band_label: str | None = None
    polarisation_type: str | None = None
    n_feeds: int | None = None
    n_polarisations: int | None = None
    tsys_k: float | None = Field(default=None, sa_type=Float)
    diagram_path: str | None = None
    diagram_sha256: str | None = None
    valid_from: datetime = _created_at_field()
    valid_to: datetime | None = Field(default=None, sa_column=_timestamp())

    __table_args__ = (
        UniqueConstraint(
            "facility_id",
            "name",
            "valid_from",
            name="uq_receiver_facility_name_version",
        ),
    )


class Backend(SQLModel, table=True):
    """The digitising backend: the board that turns the analogue signal into data."""

    __tablename__ = "backend"

    backend_id: int | None = Field(default=None, primary_key=True)
    facility_id: int = Field(foreign_key="facility.facility_id", ondelete="CASCADE", index=True)
    name: str
    model: str | None = None
    serial: str | None = None
    hw_platform: str | None = None
    adc_variant: str | None = None
    connection_type: str | None = None
    notes: str | None = None

    __table_args__ = (UniqueConstraint("facility_id", "name", name="uq_backend_facility_name"),)


class Host(SQLModel, table=True):
    """A machine of the installation (control, acquisition, storage, monitor)."""

    __tablename__ = "host"

    host_id: int | None = Field(default=None, primary_key=True)
    facility_id: int = Field(foreign_key="facility.facility_id", ondelete="CASCADE", index=True)
    hostname: str = Field(index=True, unique=True)
    role: str
    ip_1gbe: str | None = None
    ip_40gbe: str | None = None
    mac: str | None = None
    serial_device: str | None = None
    os: str | None = None
    notes: str | None = None


# --------------------------------------------------------------------------- #
# B. Mode definitions: the FPG × register map × control script triple (F2)
# --------------------------------------------------------------------------- #


class FirmwareImage(SQLModel, table=True):
    """A bitstream (``.fpg``) and the facts its generated documentation declares.

    ``sha256`` is unique on its own: the bitstream *is* its content, so two rows
    with the same hash would be the same artefact registered twice. The
    ``(name, sha256)`` pair is indexed instead of constrained, because a design
    legitimately has several revisions with the same name.
    """

    __tablename__ = "firmware_image"

    firmware_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    path: str
    sha256: str = Field(index=True, unique=True)
    md5: str | None = None
    size_bytes: int | None = Field(default=None, sa_type=BigInteger)
    interface_version: int | None = None
    hw_sys: str | None = None
    yellow_blocks: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    checksums: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    design: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    git: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    register_doc_generated_at: datetime | None = Field(default=None, sa_column=_timestamp())
    created_at: datetime = _created_at_field()


class RegisterMap(SQLModel, table=True):
    """The register documentation generated from one bitstream (at most one)."""

    __tablename__ = "register_map"

    register_map_id: int | None = Field(default=None, primary_key=True)
    firmware_id: int = Field(
        foreign_key="firmware_image.firmware_id",
        ondelete="CASCADE",
        index=True,
        unique=True,
    )
    path: str
    sha256: str = Field(index=True)
    generator: str | None = None
    generated_at: datetime | None = Field(default=None, sa_column=_timestamp())
    register_count: int | None = None
    registers: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    constants: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    symbolic_values: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    python_script: dict[str, object] | None = Field(default=None, sa_column=_json_column())


class ControlSoftware(SQLModel, table=True):
    """The Python script that configures the board (py2.7 + casperfpga)."""

    __tablename__ = "control_software"

    software_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    path: str
    sha256: str = Field(index=True)
    version: str | None = None
    python_version: str | None = None
    contract: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    created_at: datetime = _created_at_field()

    __table_args__ = (UniqueConstraint("name", "sha256", name="uq_control_software_name_sha256"),)


class ConfigProfile(SQLModel, table=True):
    """A runtime configuration file (``<design>.config.yaml``) and its values."""

    __tablename__ = "config_profile"

    profile_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    path: str
    sha256: str = Field(index=True)
    values: dict[str, object] = Field(sa_column=_json_column(nullable=False))
    created_at: datetime = _created_at_field()


class BackendMode(SQLModel, table=True):
    """One coherent way of observing: firmware × register map × control script.

    This is the row that answers "which bitstream produced this run" — and the
    reason the three references are ``RESTRICT``: a mode that is used cannot have
    its artefacts deleted from under it.
    """

    __tablename__ = "backend_mode"

    mode_id: int | None = Field(default=None, primary_key=True)
    facility_id: int = Field(foreign_key="facility.facility_id", ondelete="CASCADE", index=True)
    name: str
    firmware_id: int = Field(foreign_key="firmware_image.firmware_id", ondelete="RESTRICT")
    register_map_id: int = Field(foreign_key="register_map.register_map_id", ondelete="RESTRICT")
    control_software_id: int = Field(
        foreign_key="control_software.software_id", ondelete="RESTRICT"
    )
    backend_model: str | None = None
    defaults: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    description: str | None = None
    created_at: datetime = _created_at_field()

    __table_args__ = (
        UniqueConstraint("facility_id", "name", name="uq_backend_mode_facility_name"),
    )


class BackendModeProfile(SQLModel, table=True):
    """Which configuration profiles are valid for which mode."""

    __tablename__ = "backend_mode_profile"

    mode_id: int = Field(foreign_key="backend_mode.mode_id", ondelete="CASCADE", primary_key=True)
    profile_id: int = Field(
        foreign_key="config_profile.profile_id", ondelete="CASCADE", primary_key=True
    )


# --------------------------------------------------------------------------- #
# C. People and planning
# --------------------------------------------------------------------------- #


class Person(SQLModel, table=True):
    """Scientific identity: the person credited for the work."""

    __tablename__ = "person"

    person_id: int | None = Field(default=None, primary_key=True)
    full_name: str = Field(index=True)
    email: str | None = Field(default=None, index=True)
    orcid: str | None = None
    institution: str | None = None
    stage: str | None = None
    created_at: datetime = _created_at_field()


class Account(SQLModel, table=True):
    """Access identity: how a person authenticates (OS user or GUI login)."""

    __tablename__ = "account"

    account_id: int | None = Field(default=None, primary_key=True)
    person_id: int = Field(foreign_key="person.person_id", ondelete="RESTRICT", index=True)
    username: str = Field(index=True, unique=True)
    os_user: str | None = Field(default=None, unique=True)
    password_hash: str | None = None
    role: str = "scientist"
    active: bool = True
    created_at: datetime = _created_at_field()
    last_login_at: datetime | None = Field(default=None, sa_column=_timestamp())


class Project(SQLModel, table=True):
    """A science project (``code`` maps to ``primary_header.PROJECT_ID``)."""

    __tablename__ = "project"

    project_id: int | None = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True)
    name: str = Field(index=True)
    description: str | None = None
    pi: str | None = None
    team: str | None = None
    active: bool = True
    created_at: datetime = _created_at_field()


class Membership(SQLModel, table=True):
    """Attribution: a person's role inside a project."""

    __tablename__ = "membership"

    project_id: int = Field(primary_key=True, foreign_key="project.project_id", ondelete="CASCADE")
    person_id: int = Field(primary_key=True, foreign_key="person.person_id", ondelete="CASCADE")
    role: str = "co-i"


class ObservationRequest(SQLModel, table=True):
    """The approved plan of a session: a *snapshot*, never a path."""

    __tablename__ = "observation_request"

    request_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    session_name: str | None = Field(default=None, index=True)
    description: str | None = None
    project_id: int | None = Field(
        default=None, foreign_key="project.project_id", ondelete="SET NULL", index=True
    )
    requested_by: int | None = Field(
        default=None, foreign_key="person.person_id", ondelete="SET NULL"
    )
    planned_start: datetime | None = Field(default=None, sa_column=_timestamp())
    planned_end: datetime | None = Field(default=None, sa_column=_timestamp())
    plan_path: str | None = None
    plan_sha256: str = Field(index=True)
    plan: dict[str, object] = Field(default_factory=dict, sa_column=_json_column(nullable=False))
    created_at: datetime = _created_at_field()


class Procedure(SQLModel, table=True):
    """A versioned procedure (pipeline step) that turns products into products."""

    __tablename__ = "procedure"

    procedure_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    version: str
    kind: str | None = None
    repo_url: str | None = None
    commit_sha: str | None = None
    container_digest: str | None = None
    entrypoint: str | None = None
    hash: str | None = None
    description: str | None = None
    created_at: datetime = _created_at_field()


# --------------------------------------------------------------------------- #
# D. Execution
# --------------------------------------------------------------------------- #


class SessionRun(SQLModel, table=True):
    """One observing session — one SDHDF file (the ObsCore entity)."""

    __tablename__ = "session_run"

    run_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    session_name: str | None = Field(default=None, index=True)
    facility_id: int = Field(foreign_key="facility.facility_id", ondelete="RESTRICT", index=True)
    backend_id: int | None = Field(
        default=None, foreign_key="backend.backend_id", ondelete="SET NULL"
    )
    mode_id: int | None = Field(
        default=None, foreign_key="backend_mode.mode_id", ondelete="SET NULL"
    )
    project_id: int | None = Field(
        default=None, foreign_key="project.project_id", ondelete="SET NULL", index=True
    )
    request_id: int | None = Field(
        default=None, foreign_key="observation_request.request_id", ondelete="SET NULL"
    )
    observer_id: int | None = Field(
        default=None, foreign_key="person.person_id", ondelete="SET NULL"
    )
    operator_id: int | None = Field(
        default=None, foreign_key="account.account_id", ondelete="SET NULL"
    )
    utc_start: datetime | None = Field(default=None, sa_column=_timestamp())
    utc_end: datetime | None = Field(default=None, sa_column=_timestamp())
    status: str = Field(default="planned", index=True)
    calibration_mode: str | None = None
    plan_sha256: str | None = None
    timebase: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    n_passes: int | None = None
    notes: str | None = None

    # Cache of the primary product (kind = 'sdhdf'): the file is the authority,
    # these columns make the common queries cheap; `catalog verify` re-checks.
    sdhdf_path: str | None = None
    sdhdf_sha256: str | None = Field(default=None, index=True)
    sdhdf_size_bytes: int | None = Field(default=None, sa_type=BigInteger)
    cache_verified_at: datetime | None = Field(default=None, sa_column=_timestamp())

    # ObsCore subset (ADR-0011 §8). obs_id = name, t_min/t_max = utc_start/utc_end.
    obs_collection: str | None = None
    target_name: str | None = None
    s_ra: float | None = Field(default=None, sa_type=Float)
    s_dec: float | None = Field(default=None, sa_type=Float)
    s_fov: float | None = Field(default=None, sa_type=Float)
    s_resolution: float | None = Field(default=None, sa_type=Float)
    t_exptime: float | None = Field(default=None, sa_type=Float)
    em_min: float | None = Field(default=None, sa_type=Float)
    em_max: float | None = Field(default=None, sa_type=Float)
    pol_states: str | None = None
    instrument_name: str | None = None
    facility_name: str | None = None
    access_url: str | None = None
    access_format: str | None = None
    access_estsize: int | None = Field(default=None, sa_type=BigInteger)
    calib_level: int = Field(default=0, sa_type=SmallInteger)

    created_at: datetime = _created_at_field()
    updated_at: datetime | None = Field(default=None, sa_column=_timestamp())


class RunPass(SQLModel, table=True):
    """An observing pass inside a run (the ``[[observations]]`` series)."""

    __tablename__ = "run_pass"

    pass_id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="session_run.run_id", ondelete="CASCADE", index=True)
    ordinal: int
    name: str
    kind: str = Field(index=True)
    utc_start: datetime | None = Field(default=None, sa_column=_timestamp())
    utc_end: datetime | None = Field(default=None, sa_column=_timestamp())
    duration_s: float | None = Field(default=None, sa_type=Float)
    calibration_mode: str | None = None
    source: str | None = None
    stream_transport: str | None = None
    decimation: int | None = None
    integration: int | None = None
    n_fft: int | None = None
    n_channels: int | None = None
    description: str | None = None


class RuntimeSnapshot(SQLModel, table=True):
    """What was actually written to the board — and what it read back.

    ``resolved`` is the merged intent (defaults < profile < CLI) and
    ``effective`` is the device readback; keeping them apart is what makes "we
    asked for X and the board shows Y" representable instead of assumed away.
    """

    __tablename__ = "runtime_snapshot"

    snapshot_id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="session_run.run_id", ondelete="CASCADE", index=True)
    profile_id: int | None = Field(
        default=None, foreign_key="config_profile.profile_id", ondelete="SET NULL"
    )
    profile_sha256: str | None = None
    resolved: dict[str, Any] = Field(sa_column=_json_column(nullable=False))
    effective: dict[str, Any] | None = Field(default=None, sa_column=_json_column())
    source: str
    created_at: datetime = _created_at_field()


class SessionReport(SQLModel, table=True):
    """Normalised acquisition report (``data/sessao_<UTC>.json``).

    ``raw`` keeps the whole document: the typed columns answer the questions the
    catalog asks today, and the raw copy keeps the ones nobody has asked yet.
    """

    __tablename__ = "session_report"

    report_id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="session_run.run_id", ondelete="CASCADE", index=True)
    path: str | None = None
    sha256: str | None = None
    status: str | None = None
    exit_code: int | None = None
    error: str | None = None
    adc_configured: bool | None = None
    ddc_centre_freq_hz: float | None = Field(default=None, sa_type=Float)
    spead_dest_ip: str | None = None
    spead_dest_port: int | None = None
    acc_cnt_first: int | None = Field(default=None, sa_type=BigInteger)
    acc_cnt_second: int | None = Field(default=None, sa_type=BigInteger)
    packets: int | None = Field(default=None, sa_type=BigInteger)
    rate_mb_s: float | None = Field(default=None, sa_type=Float)
    warnings: list[Any] | None = Field(default=None, sa_column=_json_column())
    raw: dict[str, Any] | None = Field(default=None, sa_column=_json_column())
    recorded_at: datetime = _created_at_field()


class Pointing(SQLModel, table=True):
    """One pointing record: the plan of a pass, a tracker sample or a cache.

    A *sample series* deliberately does not live here (≈86k rows a day for a
    drift scan); the catalog keeps the plan and the periodic summaries, and the
    time series stays in the file (ADR-0011 §6, sizing note).
    """

    __tablename__ = "pointing"

    pointing_id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="session_run.run_id", ondelete="CASCADE")
    pass_id: int | None = Field(default=None, foreign_key="run_pass.pass_id", ondelete="CASCADE")
    feed_id: int | None = Field(default=None, foreign_key="feed.feed_id", ondelete="SET NULL")
    utc: datetime | None = Field(default=None, sa_column=_timestamp())
    ra_deg: float | None = Field(default=None, sa_type=Float)
    dec_deg: float | None = Field(default=None, sa_type=Float)
    alt_deg: float | None = Field(default=None, sa_type=Float)
    az_deg: float | None = Field(default=None, sa_type=Float)
    epoch: str | None = None
    source: str
    anchor_sha256: str | None = None
    verified_at: datetime | None = Field(default=None, sa_column=_timestamp())

    __table_args__ = (Index("ix_pointing_run_utc", "run_id", "utc"),)


class SoftwareEnvironment(SQLModel, table=True):
    """Control-side versions: a cache of what the SDHDF file already records."""

    __tablename__ = "software_environment"

    env_id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="session_run.run_id", ondelete="CASCADE", index=True)
    host: str | None = None
    os: str | None = None
    kernel: str | None = None
    cpu: str | None = None
    python: str | None = None
    gcc: str | None = None
    hdf_version: str | None = None
    numpy_version: str | None = None
    astropy_version: str | None = None
    acquisition_software_id: int | None = Field(
        default=None, foreign_key="control_software.software_id", ondelete="SET NULL"
    )
    acquisition_software_hash: str | None = None
    other_python: list[Any] | None = Field(default=None, sa_column=_json_column())
    other_c: list[Any] | None = Field(default=None, sa_column=_json_column())
    recorded_at: datetime = _created_at_field()


# --------------------------------------------------------------------------- #
# F. Products and provenance
# --------------------------------------------------------------------------- #


class Product(SQLModel, table=True):
    """A registered file: the traceable unit of delivered data."""

    __tablename__ = "product"

    product_id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="session_run.run_id", ondelete="CASCADE", index=True)
    kind: str = Field(index=True)
    name: str
    path: str
    sha256: str = Field(index=True)
    size_bytes: int | None = Field(default=None, sa_type=BigInteger)
    media: str | None = None
    host: str | None = None
    sdhdf_class: str | None = None
    calib_level: int = Field(default=0, sa_type=SmallInteger)
    registered_by: int | None = Field(
        default=None, foreign_key="account.account_id", ondelete="SET NULL"
    )
    registered_at: datetime = _created_at_field()
    deleted_at: datetime | None = Field(default=None, sa_column=_timestamp())


class ProductLocation(SQLModel, table=True):
    """Where an (immutable) product currently lives — history, not a rewrite."""

    __tablename__ = "product_location"

    product_id: int = Field(primary_key=True, foreign_key="product.product_id", ondelete="CASCADE")
    host: str = Field(primary_key=True)
    path: str = Field(primary_key=True)
    media: str | None = None
    seen_at: datetime = _created_at_field()


class ProductLineage(SQLModel, table=True):
    """A provenance edge between two products (W3C PROV ``wasDerivedFrom``)."""

    __tablename__ = "product_lineage"

    parent_product_id: int = Field(
        primary_key=True, foreign_key="product.product_id", ondelete="CASCADE"
    )
    child_product_id: int = Field(
        primary_key=True, foreign_key="product.product_id", ondelete="CASCADE"
    )
    relation: str = Field(default="derived_from", primary_key=True)
    pipeline_run_id: int | None = Field(default=None, index=True)


class PipelineRun(SQLModel, table=True):
    """A processing activity (W3C PROV ``activity``)."""

    __tablename__ = "pipeline_run"

    pipeline_run_id: int | None = Field(default=None, primary_key=True)
    procedure_id: int = Field(foreign_key="procedure.procedure_id", ondelete="RESTRICT", index=True)
    run_id: int | None = Field(
        default=None, foreign_key="session_run.run_id", ondelete="SET NULL", index=True
    )
    status: str | None = None
    host: str | None = None
    parameters: dict[str, object] | None = Field(default=None, sa_column=_json_column())
    started_at: datetime | None = Field(default=None, sa_column=_timestamp())
    finished_at: datetime | None = Field(default=None, sa_column=_timestamp())
    log_path: str | None = None
    log_sha256: str | None = None
    created_by: int | None = Field(
        default=None, foreign_key="account.account_id", ondelete="SET NULL"
    )


class PipelineRunIo(SQLModel, table=True):
    """One input or output of a pipeline run."""

    __tablename__ = "pipeline_run_io"

    pipeline_run_id: int = Field(
        primary_key=True, foreign_key="pipeline_run.pipeline_run_id", ondelete="CASCADE"
    )
    product_id: int = Field(primary_key=True, foreign_key="product.product_id", ondelete="CASCADE")
    direction: str = Field(primary_key=True)


class Release(SQLModel, table=True):
    """A published set of products (optionally with a DOI)."""

    __tablename__ = "release"

    release_id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    description: str | None = None
    manifest_sha256: str | None = None
    doi: str | None = None
    created_by: int | None = Field(
        default=None, foreign_key="person.person_id", ondelete="SET NULL"
    )
    created_at: datetime = _created_at_field()
    published_at: datetime | None = Field(default=None, sa_column=_timestamp())


class ReleaseProduct(SQLModel, table=True):
    """Membership of a product in a release."""

    __tablename__ = "release_product"

    release_id: int = Field(primary_key=True, foreign_key="release.release_id", ondelete="CASCADE")
    product_id: int = Field(primary_key=True, foreign_key="product.product_id", ondelete="CASCADE")


# --------------------------------------------------------------------------- #
# Introspection helpers
# --------------------------------------------------------------------------- #

#: Table name of the W3C PROV activity record, referenced by ``product_lineage``.
PIPELINE_RUN_TABLE = PipelineRun.__tablename__


def catalog_table_names() -> tuple[str, ...]:
    """Return every table registered by this module (provisioning/status).

    Importing this module registers the F1 tables on the shared
    ``SQLModel.metadata``; the helper is what ``catalog db init`` and
    ``catalog db status`` compare the live database against.
    """
    return tuple(SQLModel.metadata.tables)


def catalog_models() -> Sequence[type[SQLModel]]:
    """Return the model classes, in dependency order (for documentation)."""
    return (
        Site,
        Facility,
        Antenna,
        Feed,
        Receiver,
        Backend,
        Host,
        FirmwareImage,
        RegisterMap,
        ControlSoftware,
        ConfigProfile,
        BackendMode,
        BackendModeProfile,
        Person,
        Account,
        Project,
        Membership,
        ObservationRequest,
        Procedure,
        SessionRun,
        RunPass,
        RuntimeSnapshot,
        SessionReport,
        Pointing,
        SoftwareEnvironment,
        Product,
        ProductLocation,
        ProductLineage,
        PipelineRun,
        PipelineRunIo,
        Release,
        ReleaseProduct,
    )
