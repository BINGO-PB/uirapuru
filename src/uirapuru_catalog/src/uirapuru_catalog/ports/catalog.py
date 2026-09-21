"""src/uirapuru_catalog/src/uirapuru_catalog/ports/catalog.py

``CatalogPort`` — the interface of the telescope catalog, plus the neutral
exceptions and the small enum-ish helpers the callers need.

Everything that consumes the catalog (the recorder, the CLI, tests, a future
HTTP API) depends on this protocol only: PostgreSQL today, anything else
tomorrow, with no change in the callers.

The neutral errors matter as much as the methods. ``RunAlreadyClosedError``
carries the catalog *policy* (a closed run is delivered data: touching it
requires an explicit ``force``), and it is raised **before** anything is
written, so a refused call leaves the filesystem untouched.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from uirapuru_catalog.domain.enums import (
    BackendModel,
    CalibrationLevel,
    HostRole,
    MountType,
    ProductKind,
    Role,
    RunStatus,
)
from uirapuru_catalog.domain.models import (
    AccountInfo,
    AntennaInfo,
    BackendInfo,
    BackendModeDraft,
    BackendModeInfo,
    ConfigProfileDraft,
    ConfigProfileInfo,
    ControlSoftwareDraft,
    ControlSoftwareInfo,
    EnvironmentDraft,
    EnvironmentInfo,
    FacilityInfo,
    FeedInfo,
    FirmwareImageDraft,
    FirmwareImageInfo,
    HostInfo,
    IoDraft,
    LineageDraft,
    MembershipDraft,
    ObsCoreFields,
    PassDraft,
    PassInfo,
    PersonInfo,
    PipelineRunDraft,
    PipelineRunInfo,
    PointingDraft,
    PointingInfo,
    ProcedureInfo,
    ProductDraft,
    ProductInfo,
    ProjectInfo,
    ReceiverInfo,
    RegisterMapDraft,
    RegisterMapInfo,
    RequestInfo,
    RunDraft,
    RunInfo,
    SessionReportDraft,
    SessionReportInfo,
    SiteInfo,
    SnapshotDraft,
    SnapshotInfo,
)


class RunAlreadyClosedError(RuntimeError):
    """A closed run was modified without an explicit ``force``.

    Catalog policy: a closed run is *delivered data*. Re-opening or re-closing
    it must be explicit (``force=True``), and the recorded products are then
    **merged**, never dropped.
    """


class UnknownRunError(LookupError):
    """The requested run is not in the catalog."""


class UnknownArtifactError(LookupError):
    """An inventory or artefact row referenced by name/hash is not registered.

    The modes are built out of *content hashes* (ADR-0011 §4), so a typo or a
    never-imported artefact is a normal operator mistake and gets its own error
    instead of a foreign-key failure from the database.
    """


class CatalogPort(Protocol):
    """Operations the catalog offers to its consumers."""

    # ---------------------------------------------------------------- inventory

    def ensure_site(
        self,
        *,
        name: str,
        latitude_deg: float,
        longitude_deg: float,
        elevation_m: float,
        timezone: str,
    ) -> SiteInfo:
        """Return the site ``name``, creating it with the given geography."""
        ...

    def ensure_facility(self, *, site_id: int, name: str, kind: str = "telescope") -> FacilityInfo:
        """Return the facility ``name`` at ``site_id``, creating it if needed."""
        ...

    def ensure_antenna(
        self,
        *,
        facility_id: int,
        name: str,
        mount_type: MountType | None = None,
        aperture_m: float | None = None,
        feed_count: int | None = None,
        notes: str | None = None,
    ) -> AntennaInfo:
        """Return the antenna ``name`` of a facility, creating it if needed.

        An existing row is only *completed*: fields that are still empty are
        filled in, nothing already recorded is overwritten.
        """
        ...

    def ensure_feed(
        self,
        *,
        antenna_id: int,
        label: str,
        position_x_m: float | None = None,
        position_y_m: float | None = None,
    ) -> FeedInfo:
        """Return the feed ``label`` of an antenna, creating it if needed."""
        ...

    def ensure_receiver(
        self,
        *,
        facility_id: int,
        name: str,
        antenna_id: int | None = None,
        band_label: str | None = None,
        polarisation_type: str | None = None,
        n_feeds: int | None = None,
        n_polarisations: int | None = None,
        tsys_k: float | None = None,
        diagram_path: str | None = None,
        diagram_sha256: str | None = None,
    ) -> ReceiverInfo:
        """Return the *current* receiver ``name``, creating it if needed.

        Current means ``valid_to IS NULL``: a replacement receiver is a new row
        with its own ``valid_from``, never an overwritten one.
        """
        ...

    def ensure_backend(
        self,
        *,
        facility_id: int,
        name: str,
        model: BackendModel | None = None,
        serial: str | None = None,
        hw_platform: str | None = None,
        adc_variant: str | None = None,
        connection_type: str | None = None,
        notes: str | None = None,
    ) -> BackendInfo:
        """Return the backend ``name`` of a facility, creating it if needed."""
        ...

    def ensure_host(
        self,
        *,
        facility_id: int,
        hostname: str,
        role: HostRole,
        ip_1gbe: str | None = None,
        ip_40gbe: str | None = None,
        mac: str | None = None,
        serial_device: str | None = None,
        os: str | None = None,
        notes: str | None = None,
    ) -> HostInfo:
        """Return the machine ``hostname``, creating it if needed."""
        ...

    def list_antennas(self, *, facility_id: int | None = None) -> list[AntennaInfo]:
        """List the antennas, optionally restricted to one facility."""
        ...

    def list_receivers(self, *, facility_id: int | None = None) -> list[ReceiverInfo]:
        """List the current receivers, optionally of one facility."""
        ...

    def list_backends(self, *, facility_id: int | None = None) -> list[BackendInfo]:
        """List the backends, optionally of one facility."""
        ...

    def get_backend(self, *, name: str, facility_id: int | None = None) -> BackendInfo:
        """Return the backend ``name``; ``UnknownArtifactError`` when unknown."""
        ...

    def list_hosts(self, *, facility_id: int | None = None) -> list[HostInfo]:
        """List the machines, optionally of one facility."""
        ...

    # --------------------------------------------------------- mode definitions

    def register_firmware(self, draft: FirmwareImageDraft) -> FirmwareImageInfo:
        """Register a bitstream; the content hash *is* its identity.

        Registering the same hash again is a no-op (the artefact is immutable);
        the same name with a new hash is a new revision, which is exactly what a
        recompiled design is.
        """
        ...

    def get_firmware(
        self, *, sha256: str | None = None, name: str | None = None
    ) -> FirmwareImageInfo:
        """Return a bitstream by content hash; by name, the newest revision.

        Raises ``UnknownArtifactError`` when neither is registered.
        """
        ...

    def list_firmware(self) -> list[FirmwareImageInfo]:
        """List the registered bitstreams, newest first."""
        ...

    def register_register_map(self, draft: RegisterMapDraft) -> RegisterMapInfo:
        """Register the register documentation of a bitstream (one per bitstream).

        Unlike the bitstream, this is a *derived* artefact: regenerating it (a
        better generator, more detail) replaces the row instead of piling up
        revisions. The bitstream it describes never changes.
        """
        ...

    def get_register_map(self, *, firmware_sha256: str) -> RegisterMapInfo:
        """Return the register map of a bitstream; ``UnknownArtifactError`` if none."""
        ...

    def register_control_software(self, draft: ControlSoftwareDraft) -> ControlSoftwareInfo:
        """Register a control script (identity: ``(name, sha256)``)."""
        ...

    def get_control_software(
        self, *, sha256: str | None = None, name: str | None = None
    ) -> ControlSoftwareInfo:
        """Return a control script by hash; by name, the newest revision."""
        ...

    def list_control_software(self) -> list[ControlSoftwareInfo]:
        """List the registered control scripts."""
        ...

    def register_config_profile(self, draft: ConfigProfileDraft) -> ConfigProfileInfo:
        """Register a configuration profile, keyed by name.

        A profile is *edited*, not compiled: re-importing a changed file updates
        the row. What a specific run used is recorded per run by
        ``runtime_snapshot.profile_sha256`` (F3), which is where the immutable
        truth of a session lives.
        """
        ...

    def get_config_profile(
        self, *, name: str | None = None, sha256: str | None = None
    ) -> ConfigProfileInfo:
        """Return a configuration profile by name or content hash."""
        ...

    def list_config_profiles(self) -> list[ConfigProfileInfo]:
        """List the registered configuration profiles."""
        ...

    def define_backend_mode(self, draft: BackendModeDraft) -> BackendModeInfo:
        """Register (or redefine) a backend mode inside a facility.

        Redefining a name updates the triple and *replaces* the profile links:
        the mode means "these artefacts now", and the history of what a past run
        used lives in the run, not here.
        """
        ...

    def get_backend_mode(self, *, name: str, facility_id: int | None = None) -> BackendModeInfo:
        """Return the mode ``name``; ``UnknownArtifactError`` when unknown."""
        ...

    def list_backend_modes(self, *, facility_id: int | None = None) -> list[BackendModeInfo]:
        """List the backend modes, optionally of one facility."""
        ...

    def ensure_project(
        self, *, code: str, name: str, description: str | None = None
    ) -> ProjectInfo:
        """Return the project ``code`` (mapped to ``PROJECT_ID``), creating it."""
        ...

    def ensure_person(
        self,
        *,
        full_name: str,
        email: str | None = None,
        institution: str | None = None,
    ) -> PersonInfo:
        """Return the person, creating it when the e-mail is unknown."""
        ...

    def ensure_account(
        self,
        *,
        person_id: int,
        username: str,
        role: Role = Role.SCIENTIST,
        os_user: str | None = None,
    ) -> AccountInfo:
        """Return the access account ``username``, creating it if needed."""
        ...

    def ensure_membership(self, draft: MembershipDraft) -> None:
        """Record (or update) a person's role inside a project."""
        ...

    def ensure_procedure(
        self,
        *,
        name: str,
        version: str,
        kind: str | None = None,
        commit_sha: str | None = None,
    ) -> ProcedureInfo:
        """Return the ``(name, version)`` procedure, creating it if needed."""
        ...

    def ensure_request(
        self,
        *,
        name: str,
        plan_sha256: str,
        plan: dict[str, object],
        session_name: str | None = None,
        project_id: int | None = None,
        requested_by: int | None = None,
    ) -> RequestInfo:
        """Record the approved plan (a snapshot, not a path)."""
        ...

    # ---------------------------------------------------------------- execution

    def open_run(self, draft: RunDraft, *, force: bool = False) -> RunInfo:
        """Open (or update) the run ``draft.name``.

        A closed run is *delivered data*: updating its metadata requires
        ``force=True``, which is what a recorder does when a calibration pass is
        appended to the session file it already registered. Without ``force`` a
        closed run raises ``RunAlreadyClosedError``.
        """
        ...

    def add_pass(self, *, run_name: str, draft: PassDraft, force: bool = False) -> PassInfo:
        """Append an observing pass to ``run_name``, refusing closed runs.

        ``force=True`` accepts a pass on a closed run (a calibration pass
        appended to the same SDHDF file); the run stays closed and the file hash
        is re-recorded by the following ``close_run``.
        """
        ...

    def close_run(
        self,
        *,
        name: str,
        utc_end: datetime,
        products: Sequence[ProductDraft],
        status: RunStatus = RunStatus.COMPLETED,
        calibration_mode: str | None = None,
        force: bool = False,
        leave_open: bool = False,
    ) -> RunInfo:
        """Close ``name`` and register its products.

        The products are *merged* into the recorded ones (never dropped), and
        the run cache columns (``sdhdf_path``/``sdhdf_sha256``/
        ``sdhdf_size_bytes``) follow the ``sdhdf`` product when one is passed.

        ``leave_open`` records the products and the file hash but leaves the run
        **running**: the session of one part of an observation stops and another
        part is still to come -- a ``hot``/``cold`` calibration taken after
        manual work on the receiver. A run that claims ``completed`` in between
        is the same lie as one that claims it with an empty file, and the open
        run is also what tells the next session that the file is *resumed*, not
        overwritten.
        """
        ...

    def get_run(self, *, name: str) -> RunInfo:
        """Return the run ``name``; ``UnknownRunError`` when absent."""
        ...

    def set_obscore(self, *, run_name: str, fields: ObsCoreFields) -> RunInfo:
        """Record the ObsCore fields of a run (typically when the file closes)."""
        ...

    def list_runs(
        self,
        *,
        facility_id: int | None = None,
        project_id: int | None = None,
        status: RunStatus | None = None,
        limit: int | None = None,
    ) -> list[RunInfo]:
        """List runs, newest first (``utc_start`` descending, nulls last)."""
        ...

    def list_passes(self, *, run_name: str) -> list[PassInfo]:
        """List the passes of a run, ordered."""
        ...

    # ------------------------------------------------------------ execution detail

    def record_snapshot(self, *, run_name: str, draft: SnapshotDraft) -> SnapshotInfo:
        """Record what was actually written to the board.

        Resolved and effective are separate snapshots: the first is the merged
        intent, the second is the readback. A run can have several (a re-upload
        within one session), so the newest one is what ``list_snapshots``
        returns first.
        """
        ...

    def list_snapshots(self, *, run_name: str) -> list[SnapshotInfo]:
        """List the runtime snapshots of a run, newest first."""
        ...

    def add_session_report(self, *, run_name: str, draft: SessionReportDraft) -> SessionReportInfo:
        """Record one acquisition report (one per pass, typically)."""
        ...

    def list_session_reports(self, *, run_name: str) -> list[SessionReportInfo]:
        """List the acquisition reports of a run, oldest first."""
        ...

    def add_pointing(self, *, run_name: str, draft: PointingDraft) -> PointingInfo:
        """Record one pointing: the plan of a pass, a tracker sample, a cache."""
        ...

    def list_pointing(self, *, run_name: str) -> list[PointingInfo]:
        """List the pointing records of a run, ordered by time."""
        ...

    def record_environment(self, *, run_name: str, draft: EnvironmentDraft) -> EnvironmentInfo:
        """Record the software environment of the control side (one per run)."""
        ...

    def get_environment(self, *, run_name: str) -> EnvironmentInfo | None:
        """Return the environment recorded for a run, when there is one."""
        ...

    # ----------------------------------------------------------------- products

    def register_product(self, *, run_name: str, draft: ProductDraft) -> ProductInfo:
        """Register one product against a run."""
        ...

    def list_products(
        self,
        *,
        run_name: str | None = None,
        kind: ProductKind | None = None,
        calib_level: CalibrationLevel | None = None,
    ) -> list[ProductInfo]:
        """List products, optionally filtered by run, kind or calibration level."""
        ...

    def set_product_hash(self, *, product_id: int, sha256: str, size_bytes: int | None) -> None:
        """Record the hash/size measured for an already registered product."""
        ...

    def record_product_location(
        self, *, product_id: int, host: str, path: str, media: str | None = None
    ) -> None:
        """Record where a (immutable) product currently lives."""
        ...

    def add_lineage(self, draft: LineageDraft) -> None:
        """Record a provenance edge between two products."""
        ...

    def register_pipeline_run(
        self, draft: PipelineRunDraft, *, io: Sequence[IoDraft] = ()
    ) -> PipelineRunInfo:
        """Record a processing activity and its inputs/outputs."""
        ...
