"""src/uirapuru_catalog/src/uirapuru_catalog/domain/models.py

Immutable value objects exchanged between the application, the ports and the
adapter — deliberately decoupled from the storage rows: the SQLModel tables may
change (a column split, a rename) without invalidating the use cases.

``*Draft`` objects are what a caller asks to register; ``*Info`` objects are
what the catalog hands back.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from uirapuru_catalog.domain.enums import (
    CalibrationLevel,
    HashStatus,
    IoDirection,
    LineageRelation,
    MembershipRole,
    PassKind,
    PointingSource,
    ProductKind,
    Role,
    RunStatus,
    SnapshotSource,
    SourceKind,
    StreamTransport,
)

# --------------------------------------------------------------------------- #
# Inventory (F1 subset: site and facility)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SiteInfo:
    """Geographic parameters of an observing site."""

    id: int
    name: str
    latitude_deg: float
    longitude_deg: float
    elevation_m: float
    timezone: str


@dataclass(frozen=True)
class FacilityInfo:
    """A telescope (or array) hosted at a site."""

    id: int
    name: str
    kind: str
    site_id: int


@dataclass(frozen=True)
class AntennaInfo:
    """An antenna (or horn) of a facility."""

    id: int
    facility_id: int
    name: str
    mount_type: str | None = None
    aperture_m: float | None = None
    feed_count: int | None = None
    notes: str | None = None


@dataclass(frozen=True)
class FeedInfo:
    """One feed of an antenna (``HORN_01``/``beam_0`` in the SDHDF metadata)."""

    id: int
    antenna_id: int
    label: str
    position_x_m: float | None = None
    position_y_m: float | None = None
    active: bool = True


@dataclass(frozen=True)
class ReceiverInfo:
    """A receiver: the analogue chain between a feed and a backend."""

    id: int
    facility_id: int
    name: str
    antenna_id: int | None = None
    band_label: str | None = None
    polarisation_type: str | None = None
    n_feeds: int | None = None
    n_polarisations: int | None = None
    tsys_k: float | None = None
    diagram_path: str | None = None
    diagram_sha256: str | None = None


@dataclass(frozen=True)
class BackendInfo:
    """The digitising backend: the board that produces the data."""

    id: int
    facility_id: int
    name: str
    model: str | None = None
    serial: str | None = None
    hw_platform: str | None = None
    adc_variant: str | None = None
    connection_type: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class HostInfo:
    """A machine of the installation (control, acquisition, storage, monitor)."""

    id: int
    facility_id: int
    hostname: str
    role: str
    ip_1gbe: str | None = None
    ip_40gbe: str | None = None
    mac: str | None = None
    serial_device: str | None = None
    os: str | None = None
    notes: str | None = None


# --------------------------------------------------------------------------- #
# Mode definitions: the FPG × register map × control script triple (F2)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FirmwareImageDraft:
    """A bitstream (``.fpg``) and what its generated documentation declares.

    ``sha256`` is the content address of the bitstream itself: the same design
    compiled twice is *not* the same artefact, and only the hash can tell.
    """

    name: str
    path: str
    sha256: str
    md5: str | None = None
    size_bytes: int | None = None
    interface_version: int | None = None
    hw_sys: str | None = None
    yellow_blocks: dict[str, object] | None = None
    checksums: dict[str, object] | None = None
    design: dict[str, object] | None = None
    git: dict[str, object] | None = None
    register_doc_generated_at: datetime | None = None


@dataclass(frozen=True)
class FirmwareImageInfo:
    """A registered bitstream, with the documentation that belongs to it."""

    id: int
    name: str
    path: str
    sha256: str
    md5: str | None = None
    size_bytes: int | None = None
    hw_sys: str | None = None
    register_map_id: int | None = None
    register_map_sha256: str | None = None


@dataclass(frozen=True)
class RegisterMapDraft:
    """The register documentation generated from a bitstream."""

    firmware_sha256: str
    path: str
    sha256: str
    generator: str | None = None
    generated_at: datetime | None = None
    register_count: int | None = None
    registers: dict[str, object] | None = None
    constants: dict[str, object] | None = None
    symbolic_values: dict[str, object] | None = None
    python_script: dict[str, object] | None = None


@dataclass(frozen=True)
class RegisterMapInfo:
    """A registered register map."""

    id: int
    firmware_id: int
    path: str
    sha256: str
    generator: str | None = None
    register_count: int | None = None


@dataclass(frozen=True)
class ControlSoftwareDraft:
    """The Python script that configures the board (py2.7 + casperfpga).

    ``contract`` records what the script *accepts* (its argv options) and which
    interpreter it needs — facts that are extracted from the file, not assumed.
    """

    name: str
    path: str
    sha256: str
    version: str | None = None
    python_version: str | None = None
    contract: dict[str, object] | None = None


@dataclass(frozen=True)
class ControlSoftwareInfo:
    """A registered control script."""

    id: int
    name: str
    path: str
    sha256: str
    version: str | None = None
    python_version: str | None = None


@dataclass(frozen=True)
class ConfigProfileDraft:
    """A runtime configuration file (``<design>.config.yaml``)."""

    name: str
    path: str
    sha256: str
    values: dict[str, object]


@dataclass(frozen=True)
class ConfigProfileInfo:
    """A registered configuration profile."""

    id: int
    name: str
    path: str
    sha256: str


@dataclass(frozen=True)
class BackendModeDraft:
    """A backend mode: the triple plus the profiles that are valid for it.

    The artefact selections are expressed as **content hashes**, not ids: that
    is the question the mode has to answer ("which bitstream produced this
    run"), and it is also what makes the command line usable — hashes are what
    the importer has just computed.
    """

    facility_id: int
    name: str
    firmware_sha256: str
    register_map_sha256: str
    control_software_sha256: str
    backend_model: str | None = None
    profiles: tuple[str, ...] = ()
    defaults: dict[str, object] | None = None
    description: str | None = None


@dataclass(frozen=True)
class BackendModeInfo:
    """A registered backend mode, with the hashes it binds together."""

    id: int
    facility_id: int
    name: str
    firmware_id: int
    register_map_id: int
    control_software_id: int
    firmware_sha256: str
    register_map_sha256: str
    control_software_sha256: str
    backend_model: str | None = None
    profile_ids: tuple[int, ...] = ()
    profile_names: tuple[str, ...] = ()
    defaults: dict[str, object] | None = None
    description: str | None = None


# --------------------------------------------------------------------------- #
# People and planning
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PersonInfo:
    """Scientific identity (authorship)."""

    id: int
    full_name: str
    email: str | None = None
    institution: str | None = None


@dataclass(frozen=True)
class AccountInfo:
    """Access identity (OS user / login), attached to a person."""

    id: int
    username: str
    person_id: int
    role: Role
    active: bool = True
    os_user: str | None = None


@dataclass(frozen=True)
class ProjectInfo:
    """A science project."""

    id: int
    code: str
    name: str
    active: bool = True


@dataclass(frozen=True)
class RequestInfo:
    """An approved observation plan (``observation.toml`` snapshot)."""

    id: int
    name: str
    plan_sha256: str
    session_name: str | None = None
    project_id: int | None = None


@dataclass(frozen=True)
class ProcedureInfo:
    """A versioned procedure (pipeline step) that turns products into products."""

    id: int
    name: str
    version: str
    kind: str | None = None
    commit_sha: str | None = None


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PassDraft:
    """An observing pass inside a run (the ``[[observations]]`` series)."""

    ordinal: int
    name: str
    kind: PassKind
    utc_start: datetime | None = None
    utc_end: datetime | None = None
    duration_s: float | None = None
    calibration_mode: str | None = None
    source: SourceKind | None = None
    stream_transport: StreamTransport | None = None
    decimation: int | None = None
    integration: int | None = None
    n_fft: int | None = None
    n_channels: int | None = None
    description: str | None = None


@dataclass(frozen=True)
class ObsCoreFields:
    """The IVOA ObsCore subset carried by a run (ADR-0011 §8).

    ``obs_id``, ``t_min`` and ``t_max`` are deliberately absent: they are the
    run name and its ``utc_start``/``utc_end``, projected by the ``obscore``
    view instead of stored twice.
    """

    obs_collection: str | None = None
    target_name: str | None = None
    s_ra: float | None = None
    s_dec: float | None = None
    s_fov: float | None = None
    s_resolution: float | None = None
    t_exptime: float | None = None
    em_min: float | None = None
    em_max: float | None = None
    pol_states: str | None = None
    instrument_name: str | None = None
    facility_name: str | None = None
    access_url: str | None = None
    access_format: str | None = None
    access_estsize: int | None = None
    calib_level: CalibrationLevel = CalibrationLevel.RAW


@dataclass(frozen=True)
class RunDraft:
    """A session run to open in the catalog (one SDHDF file)."""

    name: str
    facility_id: int
    backend_id: int | None = None
    mode_id: int | None = None
    requested_by: int | None = None
    session_name: str | None = None
    project_id: int | None = None
    request_id: int | None = None
    observer_id: int | None = None
    operator_id: int | None = None
    utc_start: datetime | None = None
    status: RunStatus = RunStatus.PLANNED
    calibration_mode: str | None = None
    plan_sha256: str | None = None
    timebase: dict[str, object] | None = None
    notes: str | None = None
    obscore: ObsCoreFields | None = None


@dataclass(frozen=True)
class RunInfo:
    """A cataloged run, as handed back to callers."""

    id: int
    name: str
    facility_id: int
    status: RunStatus
    utc_start: datetime | None = None
    utc_end: datetime | None = None
    calibration_mode: str | None = None
    backend_id: int | None = None
    mode_id: int | None = None
    project_id: int | None = None
    observer_id: int | None = None
    sdhdf_path: str | None = None
    sdhdf_sha256: str | None = None
    sdhdf_size_bytes: int | None = None
    t_exptime: float | None = None
    calib_level: CalibrationLevel = CalibrationLevel.RAW
    n_passes: int | None = None


@dataclass(frozen=True)
class PassInfo:
    """A cataloged pass."""

    id: int
    run_id: int
    ordinal: int
    name: str
    kind: PassKind


# --------------------------------------------------------------------------- #
# Products and provenance
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ProductDraft:
    """A file to register against a run.

    ``sha256`` is required: a product without a content hash is not traceable.
    ``size_bytes`` is optional but recorded whenever known, so that a location
    holding a different revision is detectable.
    """

    kind: ProductKind
    name: str
    path: str
    sha256: str
    size_bytes: int | None = None
    host: str | None = None
    media: str | None = None
    sdhdf_class: str | None = None
    calib_level: CalibrationLevel = CalibrationLevel.RAW
    registered_by: int | None = None


@dataclass(frozen=True)
class ProductInfo:
    """A cataloged product."""

    id: int
    run_id: int
    kind: ProductKind
    name: str
    path: str
    sha256: str
    run_name: str | None = None
    size_bytes: int | None = None
    host: str | None = None
    media: str | None = None
    sdhdf_class: str | None = None
    calib_level: CalibrationLevel = CalibrationLevel.RAW
    registered_at: datetime | None = None
    deleted_at: datetime | None = None


@dataclass(frozen=True)
class LineageDraft:
    """A provenance edge between two products."""

    parent_product_id: int
    child_product_id: int
    relation: LineageRelation = LineageRelation.DERIVED_FROM
    pipeline_run_id: int | None = None


@dataclass(frozen=True)
class PipelineRunDraft:
    """A processing activity (W3C PROV ``activity``)."""

    procedure_id: int
    run_id: int | None = None
    status: str | None = None
    host: str | None = None
    parameters: dict[str, object] = field(default_factory=dict)
    created_by: int | None = None


@dataclass(frozen=True)
class PipelineRunInfo:
    """A cataloged processing activity."""

    id: int
    procedure_id: int
    run_id: int | None = None
    status: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True)
class IoDraft:
    """One input or output of a pipeline run."""

    product_id: int
    direction: IoDirection


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class HashCheck:
    """Result of checking one recorded hash against the file on disk.

    ``product_id`` is ``None`` when the check is not about a ``product`` row:
    the derived caches of a run, and the artefacts (bitstream, register map,
    script, profile) that a run's mode declares, are checked with the same
    vocabulary so one report covers everything.
    """

    product_id: int | None
    run_name: str
    kind: str
    name: str
    path: str
    expected_sha256: str
    actual_sha256: str | None
    status: HashStatus


@dataclass(frozen=True)
class VerifyReport:
    """Aggregated result of ``catalog verify``."""

    checks: tuple[HashCheck, ...]
    rehashed: int = 0

    @property
    def ok(self) -> bool:
        """True when every checked product matched the recorded hash."""
        return all(check.status is HashStatus.OK for check in self.checks)

    @property
    def by_status(self) -> dict[HashStatus, int]:
        """Count of checked products per status."""
        counts: dict[HashStatus, int] = {}
        for check in self.checks:
            counts[check.status] = counts.get(check.status, 0) + 1
        return counts


# --------------------------------------------------------------------------- #
# Membership (attribution)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class MembershipDraft:
    """A person's role inside a project."""

    project_id: int
    person_id: int
    role: MembershipRole = MembershipRole.CO_INVESTIGATOR


# --------------------------------------------------------------------------- #
# Execution detail: what ran, with what, and what it pointed at (F3)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SnapshotDraft:
    """The configuration that was written to the board.

    ``resolved`` is the *decision* (defaults < profile < CLI) and ``effective``
    is what the board reported afterwards. Keeping both means "we asked for X
    and the board shows Y" is representable — the common failure of a register
    that silently did not take.
    """

    resolved: dict[str, object]
    source: SnapshotSource = SnapshotSource.MERGED
    effective: dict[str, object] | None = None
    profile_name: str | None = None
    profile_sha256: str | None = None


@dataclass(frozen=True)
class SnapshotInfo:
    """A recorded runtime snapshot."""

    id: int
    run_id: int
    source: str
    resolved: dict[str, object]
    effective: dict[str, object] | None = None
    profile_id: int | None = None
    profile_sha256: str | None = None


@dataclass(frozen=True)
class SessionReportDraft:
    """The normalised acquisition report (``data/sessao_<UTC>.json``).

    ``raw`` carries the whole document: the typed columns answer the questions
    the catalog asks, and the raw copy keeps the ones nobody has asked yet.
    """

    path: str
    sha256: str
    status: str | None = None
    exit_code: int | None = None
    error: str | None = None
    adc_configured: bool | None = None
    ddc_centre_freq_hz: float | None = None
    spead_dest_ip: str | None = None
    spead_dest_port: int | None = None
    acc_cnt_first: int | None = None
    acc_cnt_second: int | None = None
    packets: int | None = None
    rate_mb_s: float | None = None
    warnings: list[object] | None = None
    raw: dict[str, object] | None = None


@dataclass(frozen=True)
class SessionReportInfo:
    """A recorded session report."""

    id: int
    run_id: int
    path: str
    sha256: str
    status: str | None = None
    exit_code: int | None = None
    error: str | None = None
    packets: int | None = None
    rate_mb_s: float | None = None


@dataclass(frozen=True)
class PointingDraft:
    """One pointing record: the plan, a tracker sample, or a file cache.

    ``ordinal`` names the pass the sample belongs to (the catalog resolves it):
    pointing is per *pass*, not per sample series — the time series stays in the
    file (ADR-0011 §6, sizing note).
    """

    source: PointingSource
    utc: datetime | None = None
    ordinal: int | None = None
    feed_id: int | None = None
    ra_deg: float | None = None
    dec_deg: float | None = None
    alt_deg: float | None = None
    az_deg: float | None = None
    epoch: str | None = None
    anchor_sha256: str | None = None


@dataclass(frozen=True)
class PointingInfo:
    """A recorded pointing."""

    id: int
    run_id: int
    source: str
    pass_id: int | None = None
    feed_id: int | None = None
    utc: datetime | None = None
    ra_deg: float | None = None
    dec_deg: float | None = None
    alt_deg: float | None = None
    az_deg: float | None = None
    epoch: str | None = None
    anchor_sha256: str | None = None


@dataclass(frozen=True)
class EnvironmentDraft:
    """The software environment of the control side (a cache of the file).

    ``acquisition_software_name`` and ``acquisition_software_hash`` are resolved
    to a ``control_software`` row when one matches (by revision when the document
    carries both, then by hash, then by name) and the version string is recorded
    either way: what ran is a fact of the run, what can be inspected is a bonus.
    """

    host: str | None = None
    os: str | None = None
    kernel: str | None = None
    cpu: str | None = None
    python: str | None = None
    gcc: str | None = None
    hdf_version: str | None = None
    numpy_version: str | None = None
    astropy_version: str | None = None
    acquisition_software_name: str | None = None
    acquisition_software_hash: str | None = None
    other_python: list[object] | None = None
    other_c: list[object] | None = None


@dataclass(frozen=True)
class EnvironmentInfo:
    """A recorded software environment."""

    id: int
    run_id: int
    host: str | None = None
    os: str | None = None
    kernel: str | None = None
    cpu: str | None = None
    python: str | None = None
    gcc: str | None = None
    hdf_version: str | None = None
    numpy_version: str | None = None
    astropy_version: str | None = None
    acquisition_software_id: int | None = None
    acquisition_software_hash: str | None = None
