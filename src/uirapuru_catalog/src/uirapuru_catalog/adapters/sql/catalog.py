"""src/uirapuru_catalog/src/uirapuru_catalog/adapters/sql/catalog.py

``SqlCatalog`` — the SQL implementation of :class:`CatalogPort`.

Works against PostgreSQL (production) and SQLite (development, tests, a
standalone field machine); the callers only ever see the port.

Two behaviours are policy, not mechanics, and are therefore implemented here
once instead of being repeated by every caller:

- **A closed run is delivered data.** ``open_run``/``add_pass`` refuse to touch
  it, and ``close_run`` refuses to close it again unless ``force=True``. A
  refused call raises *before* writing anything.
- **Re-registration merges, never drops.** Registering a product whose
  ``(run, kind, path)`` already exists updates its hash — the path now holds a
  new revision — and adds a ``product_location`` row; nothing that was recorded
  disappears.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Engine, func, nullslast
from sqlmodel import Session, SQLModel, col, select

from uirapuru_catalog.adapters.sql.engine import create_catalog_engine
from uirapuru_catalog.adapters.sql.models import (
    Account,
    Antenna,
    Backend,
    BackendMode,
    BackendModeProfile,
    ConfigProfile,
    ControlSoftware,
    Facility,
    Feed,
    FirmwareImage,
    Host,
    Membership,
    ObservationRequest,
    Person,
    PipelineRun,
    PipelineRunIo,
    Pointing,
    Procedure,
    Product,
    ProductLineage,
    ProductLocation,
    Project,
    Receiver,
    RegisterMap,
    RunPass,
    RuntimeSnapshot,
    SessionReport,
    SessionRun,
    Site,
    SoftwareEnvironment,
    catalog_table_names,
)
from uirapuru_catalog.adapters.sql.views import create_views
from uirapuru_catalog.domain.enums import (
    BackendModel,
    CalibrationLevel,
    HostRole,
    MountType,
    PassKind,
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
from uirapuru_catalog.ports.catalog import (
    RunAlreadyClosedError,
    UnknownArtifactError,
    UnknownRunError,
)


def _as_utc(value: datetime | None) -> datetime | None:
    """Normalise ``value`` to an aware UTC datetime (naive input means UTC)."""
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _fill_missing(row: object, **values: object) -> bool:
    """Fill the *empty* attributes of ``row``; return True when it changed.

    The inventory rule: a row is a record of a fact, so re-registering an
    antenna/backend/host completes what is missing and never rewrites what is
    already there. A correction is an explicit edit, not a side effect of a
    second ``add``.
    """
    changed = False
    for name, value in values.items():
        if value is not None and getattr(row, name) is None:
            setattr(row, name, value)
            changed = True
    return changed


def _antenna_info(row: Antenna) -> AntennaInfo:
    assert row.antenna_id is not None
    return AntennaInfo(
        id=row.antenna_id,
        facility_id=row.facility_id,
        name=row.name,
        mount_type=row.mount_type,
        aperture_m=row.aperture_m,
        feed_count=row.feed_count,
        notes=row.notes,
    )


def _feed_info(row: Feed) -> FeedInfo:
    assert row.feed_id is not None
    return FeedInfo(
        id=row.feed_id,
        antenna_id=row.antenna_id,
        label=row.label,
        position_x_m=row.position_x_m,
        position_y_m=row.position_y_m,
        active=row.active,
    )


def _receiver_info(row: Receiver) -> ReceiverInfo:
    assert row.receiver_id is not None
    return ReceiverInfo(
        id=row.receiver_id,
        facility_id=row.facility_id,
        name=row.name,
        antenna_id=row.antenna_id,
        band_label=row.band_label,
        polarisation_type=row.polarisation_type,
        n_feeds=row.n_feeds,
        n_polarisations=row.n_polarisations,
        tsys_k=row.tsys_k,
        diagram_path=row.diagram_path,
        diagram_sha256=row.diagram_sha256,
    )


def _backend_info(row: Backend) -> BackendInfo:
    assert row.backend_id is not None
    return BackendInfo(
        id=row.backend_id,
        facility_id=row.facility_id,
        name=row.name,
        model=row.model,
        serial=row.serial,
        hw_platform=row.hw_platform,
        adc_variant=row.adc_variant,
        connection_type=row.connection_type,
        notes=row.notes,
    )


def _host_info(row: Host) -> HostInfo:
    assert row.host_id is not None
    return HostInfo(
        id=row.host_id,
        facility_id=row.facility_id,
        hostname=row.hostname,
        role=row.role,
        ip_1gbe=row.ip_1gbe,
        ip_40gbe=row.ip_40gbe,
        mac=row.mac,
        serial_device=row.serial_device,
        os=row.os,
        notes=row.notes,
    )


def _firmware_row(
    session: Session, *, sha256: str | None = None, name: str | None = None
) -> FirmwareImage | None:
    """Find a bitstream by hash, or the newest revision of a design name."""
    if sha256 is not None:
        return session.exec(
            select(FirmwareImage).where(col(FirmwareImage.sha256) == sha256)
        ).first()
    if name is not None:
        return session.exec(
            select(FirmwareImage)
            .where(col(FirmwareImage.name) == name)
            .order_by(col(FirmwareImage.created_at).desc())
        ).first()
    return None


def _firmware_row_or_raise(session: Session, sha256: str) -> FirmwareImage:
    row = _firmware_row(session, sha256=sha256)
    if row is None:
        raise UnknownArtifactError(f"unknown firmware {sha256!r}")
    return row


def _register_map_row(session: Session, firmware: FirmwareImage) -> RegisterMap | None:
    assert firmware.firmware_id is not None
    return session.exec(
        select(RegisterMap).where(col(RegisterMap.firmware_id) == firmware.firmware_id)
    ).first()


def _control_software_row(
    session: Session, *, sha256: str | None = None, name: str | None = None
) -> ControlSoftware | None:
    """Find a script by ``(name, sha256)``, by hash, or the newest of a name."""
    if sha256 is not None:
        statement = select(ControlSoftware).where(col(ControlSoftware.sha256) == sha256)
        if name is not None:
            statement = statement.where(col(ControlSoftware.name) == name)
        return session.exec(statement).first()
    if name is not None:
        return session.exec(
            select(ControlSoftware)
            .where(col(ControlSoftware.name) == name)
            .order_by(col(ControlSoftware.created_at).desc())
        ).first()
    return None


def _control_software_row_or_raise(session: Session, sha256: str) -> ControlSoftware:
    row = _control_software_row(session, sha256=sha256)
    if row is None:
        raise UnknownArtifactError(f"unknown control software {sha256!r}")
    return row


def _config_profile_row(
    session: Session, *, name: str | None = None, sha256: str | None = None
) -> ConfigProfile | None:
    if name is not None:
        return session.exec(select(ConfigProfile).where(col(ConfigProfile.name) == name)).first()
    if sha256 is not None:
        return session.exec(
            select(ConfigProfile).where(col(ConfigProfile.sha256) == sha256)
        ).first()
    return None


def _config_profile_row_or_raise(session: Session, key: str) -> ConfigProfile:
    """Resolve a profile by name *or* by content hash (both are accepted)."""
    row = _config_profile_row(session, name=key) or _config_profile_row(session, sha256=key)
    if row is None:
        raise UnknownArtifactError(f"unknown config profile {key!r}")
    return row


def _link_control_software(session: Session, draft: EnvironmentDraft) -> int | None:
    """Resolve the control script of an environment, or ``None``.

    Precision order: the exact revision (name **and** hash), then the hash alone,
    then the newest revision of that name. A document from a host whose script
    was never imported still records its version string — the link is a bonus,
    not a requirement (ADR-0011 §6).
    """
    if draft.acquisition_software_hash is not None:
        row = _control_software_row(
            session,
            sha256=draft.acquisition_software_hash,
            name=draft.acquisition_software_name,
        ) or _control_software_row(session, sha256=draft.acquisition_software_hash)
        if row is not None:
            return row.software_id
    if draft.acquisition_software_name is not None:
        named = _control_software_row(session, name=draft.acquisition_software_name)
        if named is not None:
            return named.software_id
    return None


def _firmware_info(session: Session, row: FirmwareImage) -> FirmwareImageInfo:
    assert row.firmware_id is not None
    register_map = _register_map_row(session, row)
    return FirmwareImageInfo(
        id=row.firmware_id,
        name=row.name,
        path=row.path,
        sha256=row.sha256,
        md5=row.md5,
        size_bytes=row.size_bytes,
        hw_sys=row.hw_sys,
        register_map_id=None if register_map is None else register_map.register_map_id,
        register_map_sha256=None if register_map is None else register_map.sha256,
    )


def _register_map_info(row: RegisterMap) -> RegisterMapInfo:
    assert row.register_map_id is not None
    return RegisterMapInfo(
        id=row.register_map_id,
        firmware_id=row.firmware_id,
        path=row.path,
        sha256=row.sha256,
        generator=row.generator,
        register_count=row.register_count,
    )


def _control_software_info(row: ControlSoftware) -> ControlSoftwareInfo:
    assert row.software_id is not None
    return ControlSoftwareInfo(
        id=row.software_id,
        name=row.name,
        path=row.path,
        sha256=row.sha256,
        version=row.version,
        python_version=row.python_version,
    )


def _config_profile_info(row: ConfigProfile) -> ConfigProfileInfo:
    assert row.profile_id is not None
    return ConfigProfileInfo(id=row.profile_id, name=row.name, path=row.path, sha256=row.sha256)


def _mode_info(session: Session, row: BackendMode) -> BackendModeInfo:
    """Build the info of a mode, resolving the hashes and profile names."""
    assert row.mode_id is not None
    firmware = session.get(FirmwareImage, row.firmware_id)
    register_map = session.get(RegisterMap, row.register_map_id)
    software = session.get(ControlSoftware, row.control_software_id)
    profile_ids = [
        link.profile_id
        for link in session.exec(
            select(BackendModeProfile).where(col(BackendModeProfile.mode_id) == row.mode_id)
        ).all()
    ]
    profiles = (
        session.exec(
            select(ConfigProfile)
            .where(col(ConfigProfile.profile_id).in_(profile_ids))
            .order_by(col(ConfigProfile.name))
        ).all()
        if profile_ids
        else []
    )
    return BackendModeInfo(
        id=row.mode_id,
        facility_id=row.facility_id,
        name=row.name,
        firmware_id=row.firmware_id,
        register_map_id=row.register_map_id,
        control_software_id=row.control_software_id,
        firmware_sha256="" if firmware is None else firmware.sha256,
        register_map_sha256="" if register_map is None else register_map.sha256,
        control_software_sha256="" if software is None else software.sha256,
        backend_model=row.backend_model,
        profile_ids=tuple(item.profile_id for item in profiles if item.profile_id is not None),
        profile_names=tuple(item.name for item in profiles),
        defaults=row.defaults,
        description=row.description,
    )


def _snapshot_info(row: RuntimeSnapshot) -> SnapshotInfo:
    assert row.snapshot_id is not None
    return SnapshotInfo(
        id=row.snapshot_id,
        run_id=row.run_id,
        source=row.source,
        resolved=row.resolved,
        effective=row.effective,
        profile_id=row.profile_id,
        profile_sha256=row.profile_sha256,
    )


def _session_report_info(row: SessionReport) -> SessionReportInfo:
    assert row.report_id is not None
    return SessionReportInfo(
        id=row.report_id,
        run_id=row.run_id,
        path=row.path or "",
        sha256=row.sha256 or "",
        status=row.status,
        exit_code=row.exit_code,
        error=row.error,
        packets=row.packets,
        rate_mb_s=row.rate_mb_s,
    )


def _pointing_info(row: Pointing) -> PointingInfo:
    assert row.pointing_id is not None
    return PointingInfo(
        id=row.pointing_id,
        run_id=row.run_id,
        source=row.source,
        pass_id=row.pass_id,
        feed_id=row.feed_id,
        utc=row.utc,
        ra_deg=row.ra_deg,
        dec_deg=row.dec_deg,
        alt_deg=row.alt_deg,
        az_deg=row.az_deg,
        epoch=row.epoch,
        anchor_sha256=row.anchor_sha256,
    )


def _environment_info(row: SoftwareEnvironment) -> EnvironmentInfo:
    assert row.env_id is not None
    return EnvironmentInfo(
        id=row.env_id,
        run_id=row.run_id,
        host=row.host,
        os=row.os,
        kernel=row.kernel,
        cpu=row.cpu,
        python=row.python,
        gcc=row.gcc,
        hdf_version=row.hdf_version,
        numpy_version=row.numpy_version,
        astropy_version=row.astropy_version,
        acquisition_software_id=row.acquisition_software_id,
        acquisition_software_hash=row.acquisition_software_hash,
    )


class SqlCatalog:
    """Catalog stored in a SQL database via SQLModel/SQLAlchemy."""

    def __init__(self, database_url: str, *, engine: Engine | None = None) -> None:
        self._engine = engine if engine is not None else create_catalog_engine(database_url)

    @property
    def engine(self) -> Engine:
        """The underlying SQLAlchemy engine (migrations and tests need it)."""
        return self._engine

    def initialize(self) -> tuple[str, ...]:
        """Create the tables and views if they do not exist yet."""
        SQLModel.metadata.create_all(self._engine)
        create_views(self._engine)
        return catalog_table_names()

    # --------------------------------------------------------------- inventory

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
        with Session(self._engine) as session:
            row = session.exec(select(Site).where(col(Site.name) == name)).first()
            if row is None:
                row = Site(
                    name=name,
                    latitude_deg=latitude_deg,
                    longitude_deg=longitude_deg,
                    elevation_m=elevation_m,
                    timezone=timezone,
                )
                session.add(row)
                session.commit()
                session.refresh(row)
            assert row.site_id is not None
            return SiteInfo(
                id=row.site_id,
                name=row.name,
                latitude_deg=row.latitude_deg,
                longitude_deg=row.longitude_deg,
                elevation_m=row.elevation_m,
                timezone=row.timezone,
            )

    def ensure_facility(self, *, site_id: int, name: str, kind: str = "telescope") -> FacilityInfo:
        """Return the facility ``name`` at ``site_id``, creating it if needed."""
        with Session(self._engine) as session:
            row = session.exec(select(Facility).where(col(Facility.name) == name)).first()
            if row is None:
                row = Facility(site_id=site_id, name=name, kind=kind)
                session.add(row)
                session.commit()
                session.refresh(row)
            assert row.facility_id is not None
            return FacilityInfo(
                id=row.facility_id, name=row.name, kind=row.kind, site_id=row.site_id
            )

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
        """Return the antenna ``name`` of a facility, creating it if needed."""
        values: dict[str, object] = {
            "mount_type": None if mount_type is None else str(mount_type),
            "aperture_m": aperture_m,
            "feed_count": feed_count,
            "notes": notes,
        }
        with Session(self._engine) as session:
            row = session.exec(
                select(Antenna).where(
                    col(Antenna.facility_id) == facility_id, col(Antenna.name) == name
                )
            ).first()
            if row is None:
                row = Antenna(facility_id=facility_id, name=name, **values)
                session.add(row)
                session.commit()
                session.refresh(row)
            elif _fill_missing(row, **values):
                session.commit()
                session.refresh(row)
            return _antenna_info(row)

    def ensure_feed(
        self,
        *,
        antenna_id: int,
        label: str,
        position_x_m: float | None = None,
        position_y_m: float | None = None,
    ) -> FeedInfo:
        """Return the feed ``label`` of an antenna, creating it if needed."""
        values: dict[str, object] = {
            "position_x_m": position_x_m,
            "position_y_m": position_y_m,
        }
        with Session(self._engine) as session:
            row = session.exec(
                select(Feed).where(col(Feed.antenna_id) == antenna_id, col(Feed.label) == label)
            ).first()
            if row is None:
                row = Feed(antenna_id=antenna_id, label=label, **values)
                session.add(row)
                session.commit()
                session.refresh(row)
            elif _fill_missing(row, **values):
                session.commit()
                session.refresh(row)
            return _feed_info(row)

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
        """Return the *current* receiver ``name``, creating it if needed."""
        values: dict[str, object] = {
            "antenna_id": antenna_id,
            "band_label": band_label,
            "polarisation_type": polarisation_type,
            "n_feeds": n_feeds,
            "n_polarisations": n_polarisations,
            "tsys_k": tsys_k,
            "diagram_path": diagram_path,
            "diagram_sha256": diagram_sha256,
        }
        with Session(self._engine) as session:
            row = session.exec(
                select(Receiver).where(
                    col(Receiver.facility_id) == facility_id,
                    col(Receiver.name) == name,
                    col(Receiver.valid_to).is_(None),
                )
            ).first()
            if row is None:
                row = Receiver(facility_id=facility_id, name=name, **values)
                session.add(row)
                session.commit()
                session.refresh(row)
            elif _fill_missing(row, **values):
                session.commit()
                session.refresh(row)
            return _receiver_info(row)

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
        values: dict[str, object] = {
            "model": None if model is None else str(model),
            "serial": serial,
            "hw_platform": hw_platform,
            "adc_variant": adc_variant,
            "connection_type": connection_type,
            "notes": notes,
        }
        with Session(self._engine) as session:
            row = session.exec(
                select(Backend).where(
                    col(Backend.facility_id) == facility_id, col(Backend.name) == name
                )
            ).first()
            if row is None:
                row = Backend(facility_id=facility_id, name=name, **values)
                session.add(row)
                session.commit()
                session.refresh(row)
            elif _fill_missing(row, **values):
                session.commit()
                session.refresh(row)
            return _backend_info(row)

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
        values: dict[str, object] = {
            "ip_1gbe": ip_1gbe,
            "ip_40gbe": ip_40gbe,
            "mac": mac,
            "serial_device": serial_device,
            "os": os,
            "notes": notes,
        }
        with Session(self._engine) as session:
            row = session.exec(select(Host).where(col(Host.hostname) == hostname)).first()
            if row is None:
                row = Host(facility_id=facility_id, hostname=hostname, role=str(role), **values)
                session.add(row)
                session.commit()
                session.refresh(row)
            elif _fill_missing(row, **values):
                session.commit()
                session.refresh(row)
            return _host_info(row)

    def list_antennas(self, *, facility_id: int | None = None) -> list[AntennaInfo]:
        """List the antennas, optionally restricted to one facility."""
        with Session(self._engine) as session:
            statement = select(Antenna).order_by(col(Antenna.name))
            if facility_id is not None:
                statement = statement.where(col(Antenna.facility_id) == facility_id)
            return [_antenna_info(row) for row in session.exec(statement).all()]

    def list_receivers(self, *, facility_id: int | None = None) -> list[ReceiverInfo]:
        """List the current receivers, optionally of one facility."""
        with Session(self._engine) as session:
            statement = (
                select(Receiver)
                .where(col(Receiver.valid_to).is_(None))
                .order_by(col(Receiver.name))
            )
            if facility_id is not None:
                statement = statement.where(col(Receiver.facility_id) == facility_id)
            return [_receiver_info(row) for row in session.exec(statement).all()]

    def list_backends(self, *, facility_id: int | None = None) -> list[BackendInfo]:
        """List the backends, optionally of one facility."""
        with Session(self._engine) as session:
            statement = select(Backend).order_by(col(Backend.name))
            if facility_id is not None:
                statement = statement.where(col(Backend.facility_id) == facility_id)
            return [_backend_info(row) for row in session.exec(statement).all()]

    def get_backend(self, *, name: str, facility_id: int | None = None) -> BackendInfo:
        """Return the backend ``name``."""
        with Session(self._engine) as session:
            statement = select(Backend).where(col(Backend.name) == name)
            if facility_id is not None:
                statement = statement.where(col(Backend.facility_id) == facility_id)
            row = session.exec(statement).first()
            if row is None:
                raise UnknownArtifactError(f"unknown backend {name!r}")
            return _backend_info(row)

    def list_hosts(self, *, facility_id: int | None = None) -> list[HostInfo]:
        """List the machines, optionally of one facility."""
        with Session(self._engine) as session:
            statement = select(Host).order_by(col(Host.hostname))
            if facility_id is not None:
                statement = statement.where(col(Host.facility_id) == facility_id)
            return [_host_info(row) for row in session.exec(statement).all()]

    # --------------------------------------------------------- mode definitions

    def register_firmware(self, draft: FirmwareImageDraft) -> FirmwareImageInfo:
        """Register a bitstream; the content hash *is* its identity."""
        with Session(self._engine) as session:
            row = _firmware_row(session, sha256=draft.sha256)
            if row is None:
                row = FirmwareImage(
                    name=draft.name,
                    path=draft.path,
                    sha256=draft.sha256,
                    md5=draft.md5,
                    size_bytes=draft.size_bytes,
                    interface_version=draft.interface_version,
                    hw_sys=draft.hw_sys,
                    yellow_blocks=draft.yellow_blocks,
                    checksums=draft.checksums,
                    design=draft.design,
                    git=draft.git,
                    register_doc_generated_at=_as_utc(draft.register_doc_generated_at),
                )
                session.add(row)
            # The path says *where* the bitstream is, not *which* one it is: the
            # same commit is checked out under a different prefix on another
            # machine, so registering it again from that checkout has to move
            # the recorded path with it. Keeping the first one is what made
            # `verify` report the artefact as missing in every other tree.
            row.path = draft.path
            session.commit()
            session.refresh(row)
            return _firmware_info(session, row)

    def get_firmware(
        self, *, sha256: str | None = None, name: str | None = None
    ) -> FirmwareImageInfo:
        """Return a bitstream by content hash; by name, the newest revision."""
        with Session(self._engine) as session:
            row = _firmware_row(session, sha256=sha256, name=name)
            if row is None:
                raise UnknownArtifactError(f"unknown firmware: {sha256 or name!r}")
            return _firmware_info(session, row)

    def list_firmware(self) -> list[FirmwareImageInfo]:
        """List the registered bitstreams, newest first."""
        with Session(self._engine) as session:
            rows = session.exec(
                select(FirmwareImage).order_by(col(FirmwareImage.created_at).desc())
            ).all()
            return [_firmware_info(session, row) for row in rows]

    def register_register_map(self, draft: RegisterMapDraft) -> RegisterMapInfo:
        """Register (or refresh) the register documentation of a bitstream."""
        with Session(self._engine) as session:
            firmware = _firmware_row_or_raise(session, draft.firmware_sha256)
            assert firmware.firmware_id is not None
            row = _register_map_row(session, firmware)
            if row is None:
                row = RegisterMap(firmware_id=firmware.firmware_id, path=draft.path)
                session.add(row)
            row.path = draft.path
            row.sha256 = draft.sha256
            row.generator = draft.generator
            row.generated_at = _as_utc(draft.generated_at)
            row.register_count = draft.register_count
            row.registers = draft.registers
            row.constants = draft.constants
            row.symbolic_values = draft.symbolic_values
            row.python_script = draft.python_script
            session.commit()
            session.refresh(row)
            return _register_map_info(row)

    def get_register_map(self, *, firmware_sha256: str) -> RegisterMapInfo:
        """Return the register map of a bitstream."""
        with Session(self._engine) as session:
            firmware = _firmware_row_or_raise(session, firmware_sha256)
            row = _register_map_row(session, firmware)
            if row is None:
                raise UnknownArtifactError(f"no register map for {firmware_sha256!r}")
            return _register_map_info(row)

    def register_control_software(self, draft: ControlSoftwareDraft) -> ControlSoftwareInfo:
        """Register a control script (identity: the ``(name, sha256)`` pair)."""
        with Session(self._engine) as session:
            row = _control_software_row(session, name=draft.name, sha256=draft.sha256)
            if row is None:
                row = ControlSoftware(
                    name=draft.name,
                    path=draft.path,
                    sha256=draft.sha256,
                    version=draft.version,
                    python_version=draft.python_version,
                    contract=draft.contract,
                )
                session.add(row)
            else:
                _fill_missing(
                    row,
                    version=draft.version,
                    python_version=draft.python_version,
                    contract=draft.contract,
                )
                # Same rule as the bitstream: the script is identified by its
                # ``(name, sha256)`` pair, while the path is where *this*
                # checkout keeps the file.
                row.path = draft.path
            session.commit()
            session.refresh(row)
            return _control_software_info(row)

    def get_control_software(
        self, *, sha256: str | None = None, name: str | None = None
    ) -> ControlSoftwareInfo:
        """Return a control script by hash; by name, the newest revision."""
        with Session(self._engine) as session:
            row = _control_software_row(session, sha256=sha256, name=name)
            if row is None:
                raise UnknownArtifactError(f"unknown control software: {sha256 or name!r}")
            return _control_software_info(row)

    def list_control_software(self) -> list[ControlSoftwareInfo]:
        """List the registered control scripts, by name then revision."""
        with Session(self._engine) as session:
            rows = session.exec(
                select(ControlSoftware).order_by(
                    col(ControlSoftware.name), col(ControlSoftware.created_at)
                )
            ).all()
            return [_control_software_info(row) for row in rows]

    def register_config_profile(self, draft: ConfigProfileDraft) -> ConfigProfileInfo:
        """Register (or refresh) a configuration profile, keyed by name."""
        with Session(self._engine) as session:
            row = _config_profile_row(session, name=draft.name)
            if row is None:
                row = ConfigProfile(
                    name=draft.name,
                    path=draft.path,
                    sha256=draft.sha256,
                    values=draft.values,
                )
                session.add(row)
            else:
                row.path = draft.path
                row.sha256 = draft.sha256
                row.values = draft.values
            session.commit()
            session.refresh(row)
            return _config_profile_info(row)

    def get_config_profile(
        self, *, name: str | None = None, sha256: str | None = None
    ) -> ConfigProfileInfo:
        """Return a configuration profile by name or by content hash."""
        with Session(self._engine) as session:
            row = _config_profile_row(session, name=name, sha256=sha256)
            if row is None:
                raise UnknownArtifactError(f"unknown config profile: {name or sha256!r}")
            return _config_profile_info(row)

    def list_config_profiles(self) -> list[ConfigProfileInfo]:
        """List the registered configuration profiles."""
        with Session(self._engine) as session:
            rows = session.exec(select(ConfigProfile).order_by(col(ConfigProfile.name))).all()
            return [_config_profile_info(row) for row in rows]

    def define_backend_mode(self, draft: BackendModeDraft) -> BackendModeInfo:
        """Register (or redefine) a backend mode inside a facility."""
        with Session(self._engine) as session:
            firmware = _firmware_row_or_raise(session, draft.firmware_sha256)
            register_map = _register_map_row(session, firmware)
            if register_map is None:
                raise UnknownArtifactError(f"no register map for {draft.firmware_sha256!r}")
            software = _control_software_row_or_raise(session, draft.control_software_sha256)
            row = session.exec(
                select(BackendMode).where(
                    col(BackendMode.facility_id) == draft.facility_id,
                    col(BackendMode.name) == draft.name,
                )
            ).first()
            if row is None:
                row = BackendMode(facility_id=draft.facility_id, name=draft.name)
                session.add(row)
            # the mode is *exactly* these artefacts: the register map is taken
            # from the firmware, so an incoherent triple cannot be recorded
            assert firmware.firmware_id is not None
            assert register_map.register_map_id is not None
            assert software.software_id is not None
            row.firmware_id = firmware.firmware_id
            row.register_map_id = register_map.register_map_id
            row.control_software_id = software.software_id
            row.backend_model = draft.backend_model
            row.defaults = draft.defaults
            row.description = draft.description
            session.flush()
            assert row.mode_id is not None
            for link in session.exec(
                select(BackendModeProfile).where(col(BackendModeProfile.mode_id) == row.mode_id)
            ).all():
                session.delete(link)
            for key in draft.profiles:
                profile = _config_profile_row_or_raise(session, key)
                assert profile.profile_id is not None
                session.add(BackendModeProfile(mode_id=row.mode_id, profile_id=profile.profile_id))
            session.commit()
            session.refresh(row)
            return _mode_info(session, row)

    def get_backend_mode(self, *, name: str, facility_id: int | None = None) -> BackendModeInfo:
        """Return the mode ``name``."""
        with Session(self._engine) as session:
            statement = select(BackendMode).where(col(BackendMode.name) == name)
            if facility_id is not None:
                statement = statement.where(col(BackendMode.facility_id) == facility_id)
            row = session.exec(statement).first()
            if row is None:
                raise UnknownArtifactError(f"unknown backend mode {name!r}")
            return _mode_info(session, row)

    def list_backend_modes(self, *, facility_id: int | None = None) -> list[BackendModeInfo]:
        """List the backend modes, optionally of one facility."""
        with Session(self._engine) as session:
            statement = select(BackendMode).order_by(col(BackendMode.name))
            if facility_id is not None:
                statement = statement.where(col(BackendMode.facility_id) == facility_id)
            return [_mode_info(session, row) for row in session.exec(statement).all()]

    # ------------------------------------------------------ people and planning

    def ensure_project(
        self, *, code: str, name: str, description: str | None = None
    ) -> ProjectInfo:
        """Return the project ``code`` (maps to ``PROJECT_ID``), creating it."""
        with Session(self._engine) as session:
            row = session.exec(select(Project).where(col(Project.code) == code)).first()
            if row is None:
                row = Project(code=code, name=name, description=description)
                session.add(row)
                session.commit()
                session.refresh(row)
            assert row.project_id is not None
            return ProjectInfo(id=row.project_id, code=row.code, name=row.name, active=row.active)

    def ensure_person(
        self,
        *,
        full_name: str,
        email: str | None = None,
        institution: str | None = None,
    ) -> PersonInfo:
        """Return the person, creating it when the e-mail (or name) is unknown."""
        with Session(self._engine) as session:
            row: Person | None = None
            if email:
                row = session.exec(select(Person).where(col(Person.email) == email)).first()
            if row is None:
                row = session.exec(select(Person).where(col(Person.full_name) == full_name)).first()
            if row is None:
                row = Person(full_name=full_name, email=email, institution=institution)
                session.add(row)
                session.commit()
                session.refresh(row)
            assert row.person_id is not None
            return PersonInfo(
                id=row.person_id,
                full_name=row.full_name,
                email=row.email,
                institution=row.institution,
            )

    def ensure_account(
        self,
        *,
        person_id: int,
        username: str,
        role: Role = Role.SCIENTIST,
        os_user: str | None = None,
    ) -> AccountInfo:
        """Return the access account ``username``, creating it if needed."""
        with Session(self._engine) as session:
            row = session.exec(select(Account).where(col(Account.username) == username)).first()
            if row is None:
                row = Account(
                    person_id=person_id,
                    username=username,
                    role=str(role),
                    os_user=os_user,
                )
                session.add(row)
                session.commit()
                session.refresh(row)
            assert row.account_id is not None
            return AccountInfo(
                id=row.account_id,
                username=row.username,
                person_id=row.person_id,
                role=Role(row.role),
                active=row.active,
                os_user=row.os_user,
            )

    def ensure_membership(self, draft: MembershipDraft) -> None:
        """Record (or update) a person's role inside a project."""
        with Session(self._engine) as session:
            row = session.get(Membership, (draft.project_id, draft.person_id))
            if row is None:
                session.add(
                    Membership(
                        project_id=draft.project_id,
                        person_id=draft.person_id,
                        role=str(draft.role),
                    )
                )
            else:
                row.role = str(draft.role)
            session.commit()

    def ensure_procedure(
        self,
        *,
        name: str,
        version: str,
        kind: str | None = None,
        commit_sha: str | None = None,
    ) -> ProcedureInfo:
        """Return the ``(name, version)`` procedure, creating it if needed."""
        with Session(self._engine) as session:
            row = session.exec(
                select(Procedure).where(
                    col(Procedure.name) == name, col(Procedure.version) == version
                )
            ).first()
            if row is None:
                row = Procedure(name=name, version=version, kind=kind, commit_sha=commit_sha)
                session.add(row)
                session.commit()
                session.refresh(row)
            assert row.procedure_id is not None
            return ProcedureInfo(
                id=row.procedure_id,
                name=row.name,
                version=row.version,
                kind=row.kind,
                commit_sha=row.commit_sha,
            )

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
        """Record the approved plan (a snapshot of the resolved plan)."""
        with Session(self._engine) as session:
            row = session.exec(
                select(ObservationRequest).where(col(ObservationRequest.name) == name)
            ).first()
            if row is None:
                row = ObservationRequest(name=name, plan_sha256=plan_sha256)
                session.add(row)
            row.session_name = session_name
            row.project_id = project_id
            row.requested_by = requested_by
            row.plan_sha256 = plan_sha256
            row.plan = plan
            session.commit()
            session.refresh(row)
            assert row.request_id is not None
            return RequestInfo(
                id=row.request_id,
                name=row.name,
                plan_sha256=row.plan_sha256,
                session_name=row.session_name,
                project_id=row.project_id,
            )

    # --------------------------------------------------------------- execution

    def open_run(self, draft: RunDraft, *, force: bool = False) -> RunInfo:
        """Open (or update) the run ``draft.name``; refuse a closed one.

        ``force`` accepts an update to a run that is already closed — the case
        of a calibration pass appended to the session file the run registered.
        The run stays closed until the caller closes it again.
        """
        with Session(self._engine) as session:
            row = _run_row(session, draft.name)
            if row is None:
                row = SessionRun(name=draft.name, facility_id=draft.facility_id)
                session.add(row)
            elif row.utc_end is not None and not force:
                raise RunAlreadyClosedError(
                    f"run {draft.name!r} is closed; a closed run is delivered data"
                )
            row.facility_id = draft.facility_id
            row.session_name = draft.session_name
            row.backend_id = draft.backend_id
            row.mode_id = draft.mode_id
            row.project_id = draft.project_id
            row.request_id = draft.request_id
            row.observer_id = draft.observer_id
            row.operator_id = draft.operator_id
            row.utc_start = _as_utc(draft.utc_start)
            row.status = str(draft.status)
            row.calibration_mode = draft.calibration_mode
            row.plan_sha256 = draft.plan_sha256
            row.timebase = draft.timebase
            row.notes = draft.notes
            if draft.obscore is not None:
                _apply_obscore(row, draft.obscore)
            row.updated_at = datetime.now(UTC)
            session.commit()
            session.refresh(row)
            return _run_info(row)

    def set_obscore(self, *, run_name: str, fields: ObsCoreFields) -> RunInfo:
        """Record the ObsCore fields of a run (typically when the file closes)."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            _apply_obscore(run, fields)
            run.updated_at = datetime.now(UTC)
            session.commit()
            session.refresh(run)
            return _run_info(run)

    def add_pass(self, *, run_name: str, draft: PassDraft, force: bool = False) -> PassInfo:
        """Append an observing pass to ``run_name``, refusing a closed run.

        ``force`` accepts the append on a closed run (a calibration pass
        appended to the same SDHDF file); the run stays closed and the file hash
        is re-recorded by the following ``close_run``.
        """
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            if run.utc_end is not None and not force:
                raise RunAlreadyClosedError(
                    f"run {run_name!r} is closed; refusing to add a pass to delivered data"
                )
            assert run.run_id is not None
            row = session.exec(
                select(RunPass).where(
                    RunPass.run_id == run.run_id, RunPass.ordinal == draft.ordinal
                )
            ).first()
            if row is None:
                row = RunPass(run_id=run.run_id, ordinal=draft.ordinal, name=draft.name)
                session.add(row)
            row.name = draft.name
            row.kind = str(draft.kind)
            row.utc_start = _as_utc(draft.utc_start)
            row.utc_end = _as_utc(draft.utc_end)
            row.duration_s = draft.duration_s
            row.calibration_mode = draft.calibration_mode
            row.source = None if draft.source is None else str(draft.source)
            row.stream_transport = (
                None if draft.stream_transport is None else str(draft.stream_transport)
            )
            row.decimation = draft.decimation
            row.integration = draft.integration
            row.n_fft = draft.n_fft
            row.n_channels = draft.n_channels
            row.description = draft.description
            session.flush()
            run.n_passes = _count_passes(session, run.run_id)
            session.commit()
            session.refresh(row)
            assert row.pass_id is not None
            return PassInfo(
                id=row.pass_id,
                run_id=run.run_id,
                ordinal=row.ordinal,
                name=row.name,
                kind=PassKind(row.kind),
            )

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
        """Close ``name`` and register (merging) its products.

        ``leave_open`` registers the products (and the file hash) and leaves the
        run open instead: the session of one part of an observation stops while
        another part is still to come, and the run has to say so rather than
        claim an outcome it does not have yet.
        """
        closed_at = _as_utc(utc_end)
        assert closed_at is not None
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, name)
            if run.utc_end is not None and not force and not leave_open:
                raise RunAlreadyClosedError(
                    f"run {name!r} is already closed; re-register it explicitly (force)"
                )
            if leave_open:
                # not finished: the run keeps running, and the end it does not
                # have yet is cleared so nothing downstream reads a stale one
                run.status = str(RunStatus.RUNNING)
                run.utc_end = None
                run.t_exptime = None
            else:
                run.utc_end = closed_at
                run.status = str(status)
                if calibration_mode is not None:
                    run.calibration_mode = calibration_mode
                started = _as_utc(run.utc_start)
                if started is not None:
                    run.t_exptime = (closed_at - started).total_seconds()
            recorded = _register_products(session, run, products)
            for product in recorded:
                _sync_sdhdf_cache(run, product)
            run.updated_at = datetime.now(UTC)
            session.commit()
            session.refresh(run)
            return _run_info(run)

    def get_run(self, *, name: str) -> RunInfo:
        """Return the run ``name``; ``UnknownRunError`` when absent."""
        with Session(self._engine) as session:
            return _run_info(_run_row_or_raise(session, name))

    def list_runs(
        self,
        *,
        facility_id: int | None = None,
        project_id: int | None = None,
        status: RunStatus | None = None,
        limit: int | None = None,
    ) -> list[RunInfo]:
        """List runs, newest first (``utc_start`` descending, nulls last)."""
        statement = select(SessionRun)
        if facility_id is not None:
            statement = statement.where(col(SessionRun.facility_id) == facility_id)
        if project_id is not None:
            statement = statement.where(col(SessionRun.project_id) == project_id)
        if status is not None:
            statement = statement.where(col(SessionRun.status) == str(status))
        statement = statement.order_by(nullslast(col(SessionRun.utc_start).desc()))
        if limit is not None:
            statement = statement.limit(limit)
        with Session(self._engine) as session:
            return [_run_info(row) for row in session.exec(statement).all()]

    def list_passes(self, *, run_name: str) -> list[PassInfo]:
        """List the passes of a run, ordered by ``ordinal``."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            rows = session.exec(
                select(RunPass)
                .where(col(RunPass.run_id) == run.run_id)
                .order_by(col(RunPass.ordinal))
            ).all()
            return [
                PassInfo(
                    id=row.pass_id if row.pass_id is not None else 0,
                    run_id=run.run_id,
                    ordinal=row.ordinal,
                    name=row.name,
                    kind=PassKind(row.kind),
                )
                for row in rows
            ]

    # --------------------------------------------------------- execution detail

    def record_snapshot(self, *, run_name: str, draft: SnapshotDraft) -> SnapshotInfo:
        """Record what was written to the board (and whether it read back)."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            profile = (
                None
                if draft.profile_name is None
                else _config_profile_row_or_raise(session, draft.profile_name)
            )
            # the profile hash is what makes the snapshot reproducible: when the
            # caller names a profile, its hash comes from the row, not from the
            # caller's memory of it
            profile_sha256 = draft.profile_sha256
            if profile_sha256 is None and profile is not None:
                profile_sha256 = profile.sha256
            row = RuntimeSnapshot(
                run_id=run.run_id,
                profile_id=None if profile is None else profile.profile_id,
                profile_sha256=profile_sha256,
                resolved=draft.resolved,
                effective=draft.effective,
                source=str(draft.source),
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _snapshot_info(row)

    def list_snapshots(self, *, run_name: str) -> list[SnapshotInfo]:
        """List the runtime snapshots of a run, newest first."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            rows = session.exec(
                select(RuntimeSnapshot)
                .where(col(RuntimeSnapshot.run_id) == run.run_id)
                .order_by(col(RuntimeSnapshot.created_at).desc())
            ).all()
            return [_snapshot_info(row) for row in rows]

    def add_session_report(self, *, run_name: str, draft: SessionReportDraft) -> SessionReportInfo:
        """Record one acquisition report (one per pass, typically)."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            row = SessionReport(
                run_id=run.run_id,
                path=draft.path,
                sha256=draft.sha256,
                status=draft.status,
                exit_code=draft.exit_code,
                error=draft.error,
                adc_configured=draft.adc_configured,
                ddc_centre_freq_hz=draft.ddc_centre_freq_hz,
                spead_dest_ip=draft.spead_dest_ip,
                spead_dest_port=draft.spead_dest_port,
                acc_cnt_first=draft.acc_cnt_first,
                acc_cnt_second=draft.acc_cnt_second,
                packets=draft.packets,
                rate_mb_s=draft.rate_mb_s,
                warnings=draft.warnings,
                raw=draft.raw,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _session_report_info(row)

    def list_session_reports(self, *, run_name: str) -> list[SessionReportInfo]:
        """List the acquisition reports of a run, oldest first."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            rows = session.exec(
                select(SessionReport)
                .where(col(SessionReport.run_id) == run.run_id)
                .order_by(col(SessionReport.recorded_at))
            ).all()
            return [_session_report_info(row) for row in rows]

    def add_pointing(self, *, run_name: str, draft: PointingDraft) -> PointingInfo:
        """Record one pointing: the plan of a pass, a tracker sample, a cache."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            pass_id: int | None = None
            if draft.ordinal is not None:
                pass_row = session.exec(
                    select(RunPass).where(
                        col(RunPass.run_id) == run.run_id,
                        col(RunPass.ordinal) == draft.ordinal,
                    )
                ).first()
                if pass_row is None:
                    raise UnknownArtifactError(
                        f"run {run_name!r} has no pass {draft.ordinal}: record the pass first"
                    )
                pass_id = pass_row.pass_id
            row = Pointing(
                run_id=run.run_id,
                pass_id=pass_id,
                feed_id=draft.feed_id,
                utc=_as_utc(draft.utc),
                ra_deg=draft.ra_deg,
                dec_deg=draft.dec_deg,
                alt_deg=draft.alt_deg,
                az_deg=draft.az_deg,
                epoch=draft.epoch,
                source=str(draft.source),
                anchor_sha256=draft.anchor_sha256,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _pointing_info(row)

    def list_pointing(self, *, run_name: str) -> list[PointingInfo]:
        """List the pointing records of a run, ordered by time."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            rows = session.exec(
                select(Pointing)
                .where(col(Pointing.run_id) == run.run_id)
                .order_by(nullslast(col(Pointing.utc)), col(Pointing.pointing_id))
            ).all()
            return [_pointing_info(row) for row in rows]

    def record_environment(self, *, run_name: str, draft: EnvironmentDraft) -> EnvironmentInfo:
        """Record the software environment of the control side (newest wins)."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            row = SoftwareEnvironment(
                run_id=run.run_id,
                host=draft.host,
                os=draft.os,
                kernel=draft.kernel,
                cpu=draft.cpu,
                python=draft.python,
                gcc=draft.gcc,
                hdf_version=draft.hdf_version,
                numpy_version=draft.numpy_version,
                astropy_version=draft.astropy_version,
                acquisition_software_id=_link_control_software(session, draft),
                acquisition_software_hash=draft.acquisition_software_hash,
                other_python=draft.other_python,
                other_c=draft.other_c,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _environment_info(row)

    def get_environment(self, *, run_name: str) -> EnvironmentInfo | None:
        """Return the newest environment recorded for a run."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            assert run.run_id is not None
            row = session.exec(
                select(SoftwareEnvironment)
                .where(col(SoftwareEnvironment.run_id) == run.run_id)
                .order_by(col(SoftwareEnvironment.recorded_at).desc())
            ).first()
            return None if row is None else _environment_info(row)

    # ---------------------------------------------------------------- products

    def register_product(self, *, run_name: str, draft: ProductDraft) -> ProductInfo:
        """Register one product against a run (merging on re-registration)."""
        with Session(self._engine) as session:
            run = _run_row_or_raise(session, run_name)
            rows = _register_products(session, run, (draft,))
            for row in rows:
                _sync_sdhdf_cache(run, row)
            session.commit()
            return _product_info(rows[0], run.name)

    def list_products(
        self,
        *,
        run_name: str | None = None,
        kind: ProductKind | None = None,
        calib_level: CalibrationLevel | None = None,
    ) -> list[ProductInfo]:
        """List products, optionally filtered by run, kind or calibration level."""
        statement = (
            select(Product, SessionRun.name)
            .join(SessionRun, col(Product.run_id) == col(SessionRun.run_id))
            .order_by(col(Product.registered_at), col(Product.product_id))
        )
        if run_name is not None:
            statement = statement.where(col(SessionRun.name) == run_name)
        if kind is not None:
            statement = statement.where(col(Product.kind) == str(kind))
        if calib_level is not None:
            statement = statement.where(col(Product.calib_level) == int(calib_level))
        with Session(self._engine) as session:
            rows = session.exec(statement).all()
            return [_product_info(product, name) for product, name in rows]

    def set_product_hash(self, *, product_id: int, sha256: str, size_bytes: int | None) -> None:
        """Record the hash/size measured for an already registered product."""
        with Session(self._engine) as session:
            row = session.get(Product, product_id)
            if row is None:
                raise KeyError(f"unknown product {product_id}")
            row.sha256 = sha256
            if size_bytes is not None:
                row.size_bytes = size_bytes
            session.flush()
            run = session.get(SessionRun, row.run_id)
            if run is not None:
                _sync_sdhdf_cache(run, row)
            session.commit()

    def record_product_location(
        self, *, product_id: int, host: str, path: str, media: str | None = None
    ) -> None:
        """Record where a (immutable) product currently lives."""
        with Session(self._engine) as session:
            row = session.get(ProductLocation, (product_id, host, path))
            if row is None:
                session.add(
                    ProductLocation(product_id=product_id, host=host, path=path, media=media)
                )
            else:
                row.media = media
                row.seen_at = datetime.now(UTC)
            session.commit()

    def add_lineage(self, draft: LineageDraft) -> None:
        """Record a provenance edge between two products."""
        key = (draft.parent_product_id, draft.child_product_id, str(draft.relation))
        with Session(self._engine) as session:
            existing = session.get(ProductLineage, key)
            if existing is None:
                session.add(
                    ProductLineage(
                        parent_product_id=draft.parent_product_id,
                        child_product_id=draft.child_product_id,
                        relation=str(draft.relation),
                        pipeline_run_id=draft.pipeline_run_id,
                    )
                )
            else:
                existing.pipeline_run_id = draft.pipeline_run_id
            session.commit()

    def register_pipeline_run(
        self, draft: PipelineRunDraft, *, io: Sequence[IoDraft] = ()
    ) -> PipelineRunInfo:
        """Record a processing activity and its inputs/outputs."""
        with Session(self._engine) as session:
            row = PipelineRun(
                procedure_id=draft.procedure_id,
                run_id=draft.run_id,
                status=draft.status,
                host=draft.host,
                parameters=draft.parameters,
                created_by=draft.created_by,
                started_at=datetime.now(UTC),
            )
            session.add(row)
            session.flush()
            assert row.pipeline_run_id is not None
            for item in io:
                session.add(
                    PipelineRunIo(
                        pipeline_run_id=row.pipeline_run_id,
                        product_id=item.product_id,
                        direction=str(item.direction),
                    )
                )
            session.commit()
            session.refresh(row)
            return PipelineRunInfo(
                id=row.pipeline_run_id,
                procedure_id=row.procedure_id,
                run_id=row.run_id,
                status=row.status,
                started_at=row.started_at,
                finished_at=row.finished_at,
            )


# --------------------------------------------------------------------------- #
# Row helpers
# --------------------------------------------------------------------------- #


def _run_row(session: Session, name: str) -> SessionRun | None:
    """Return the ``session_run`` row named ``name``, or ``None``."""
    return session.exec(select(SessionRun).where(col(SessionRun.name) == name)).first()


def _run_row_or_raise(session: Session, name: str) -> SessionRun:
    """Return the ``session_run`` row named ``name`` or raise ``UnknownRunError``."""
    row = _run_row(session, name)
    if row is None:
        raise UnknownRunError(f"unknown run {name!r}")
    return row


def _count_passes(session: Session, run_id: int) -> int:
    """Number of passes recorded for ``run_id``."""
    statement = select(func.count()).select_from(RunPass).where(col(RunPass.run_id) == run_id)
    return int(session.exec(statement).one())


def _apply_obscore(run: SessionRun, fields: ObsCoreFields) -> None:
    """Copy the ObsCore fields onto a ``session_run`` row."""
    run.obs_collection = fields.obs_collection
    run.target_name = fields.target_name
    run.s_ra = fields.s_ra
    run.s_dec = fields.s_dec
    run.s_fov = fields.s_fov
    run.s_resolution = fields.s_resolution
    run.t_exptime = fields.t_exptime
    run.em_min = fields.em_min
    run.em_max = fields.em_max
    run.pol_states = fields.pol_states
    run.instrument_name = fields.instrument_name
    run.facility_name = fields.facility_name
    run.access_url = fields.access_url
    run.access_format = fields.access_format
    run.access_estsize = fields.access_estsize
    run.calib_level = int(fields.calib_level)


def _register_products(
    session: Session, run: SessionRun, drafts: Sequence[ProductDraft]
) -> list[Product]:
    """Insert or update the ``drafts`` products of ``run`` (merge semantics)."""
    assert run.run_id is not None
    rows: list[Product] = []
    for draft in drafts:
        existing = session.exec(
            select(Product).where(
                Product.run_id == run.run_id,
                Product.kind == str(draft.kind),
                Product.path == draft.path,
            )
        ).first()
        if existing is None:
            existing = Product(
                run_id=run.run_id,
                kind=str(draft.kind),
                name=draft.name,
                path=draft.path,
                sha256=draft.sha256,
            )
            session.add(existing)
        else:
            # The same path now holds a new revision: the hash follows the file.
            existing.sha256 = draft.sha256
        existing.name = draft.name
        existing.size_bytes = draft.size_bytes
        existing.media = draft.media
        existing.host = draft.host
        existing.sdhdf_class = draft.sdhdf_class
        existing.calib_level = int(draft.calib_level)
        existing.registered_by = draft.registered_by
        session.flush()
        assert existing.product_id is not None
        if draft.host:
            location = session.get(ProductLocation, (existing.product_id, draft.host, draft.path))
            if location is None:
                session.add(
                    ProductLocation(
                        product_id=existing.product_id,
                        host=draft.host,
                        path=draft.path,
                        media=draft.media,
                    )
                )
        rows.append(existing)
    return rows


def _sync_sdhdf_cache(run: SessionRun, product: Product) -> None:
    """Mirror the ``sdhdf`` product row into the run's cache columns.

    The product row is canonical; these columns exist so the common queries
    ("what file is this run, and does it still hash the same?") do not need a
    join. ``catalog verify`` cross-checks the two and flags any drift.
    """
    if product.kind != ProductKind.SDHDF.value:
        return
    run.sdhdf_path = product.path
    run.sdhdf_sha256 = product.sha256
    run.sdhdf_size_bytes = product.size_bytes


def _run_info(row: SessionRun) -> RunInfo:
    """Map a ``session_run`` row to the neutral :class:`RunInfo`."""
    assert row.run_id is not None
    return RunInfo(
        id=row.run_id,
        name=row.name,
        facility_id=row.facility_id,
        status=RunStatus(row.status),
        utc_start=row.utc_start,
        utc_end=row.utc_end,
        calibration_mode=row.calibration_mode,
        backend_id=row.backend_id,
        mode_id=row.mode_id,
        project_id=row.project_id,
        observer_id=row.observer_id,
        sdhdf_path=row.sdhdf_path,
        sdhdf_sha256=row.sdhdf_sha256,
        sdhdf_size_bytes=row.sdhdf_size_bytes,
        t_exptime=row.t_exptime,
        calib_level=CalibrationLevel(row.calib_level),
        n_passes=row.n_passes,
    )


def _product_info(row: Product, run_name: str) -> ProductInfo:
    """Map a ``product`` row to the neutral :class:`ProductInfo`."""
    assert row.product_id is not None
    return ProductInfo(
        id=row.product_id,
        run_id=row.run_id,
        run_name=run_name,
        kind=ProductKind(row.kind),
        name=row.name,
        path=row.path,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        host=row.host,
        media=row.media,
        sdhdf_class=row.sdhdf_class,
        calib_level=CalibrationLevel(row.calib_level),
        registered_at=row.registered_at,
        deleted_at=row.deleted_at,
    )


__all__ = ["RunAlreadyClosedError", "SqlCatalog", "UnknownRunError"]
