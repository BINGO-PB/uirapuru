"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/adapters/catalog_registry.py

``CatalogRunRegistrar`` — the registrar the recording client actually uses: it
turns the sink's requests into catalog calls and resolves, once per process, the
inventory a run needs (site, facility, project, observer).

Three decisions are worth stating, because each one is a way the recorder could
have been built and deliberately is not:

- **Authorship, not access.** The ``--observer`` string becomes a ``person``
  (who took the data). The recorder never creates an ``account``: access is
  provisioned by an operator (``uirapuru-catalog add account``), and a recording
  process able to mint roles is a recording process able to escalate them.
- **The schema is not created on PostgreSQL.** ``create_schema`` defaults to
  *auto*: SQLite (development, tests, a field laptop) gets ``initialize()``,
  while a PostgreSQL URL is expected to have been migrated with
  ``uirapuru-catalog db upgrade`` first, so a production catalog can never
  silently diverge from the Alembic head.
- **Lazy inventory.** Nothing is written before the first run is registered, so a
  recorder started with a wrong URL fails at the first real write instead of
  leaving half an inventory behind.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.engine import make_url
from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.paths import store_path
from uirapuru_catalog.domain.enums import (
    PassKind,
    ProductKind,
    RunStatus,
    SourceKind,
    StreamTransport,
)
from uirapuru_catalog.domain.models import (
    PassDraft,
    PassInfo,
    ProductDraft,
    RunDraft,
    RunInfo,
)
from uirapuru_catalog.ports.catalog import (
    CatalogPort,
    UnknownArtifactError,
    UnknownRunError,
)

#: Geographic parameters of the Uirapuru telescope, used to create the site row.
DEFAULT_SITE_NAME = "Uirapuru"
DEFAULT_LATITUDE_DEG = -7.2719
DEFAULT_LONGITUDE_DEG = -36.8383
DEFAULT_ELEVATION_M = 550.0
DEFAULT_TIMEZONE = "America/Fortaleza"

#: Project under which operational recordings are filed when none is given.
DEFAULT_PROJECT_CODE = "uirapuru-first-light"
DEFAULT_PROJECT_NAME = "Uirapuru First Light"


def _as_str(values: Mapping[str, object], key: str, default: str) -> str:
    value = values.get(key)
    return default if value in (None, "") else str(value)


def _as_float(values: Mapping[str, object], key: str, default: float) -> float:
    value = values.get(key)
    return default if value in (None, "") else float(str(value))


def _as_optional_bool(values: Mapping[str, object], key: str) -> bool | None:
    value = values.get(key)
    return None if value is None else bool(value)


def _as_optional_str(values: Mapping[str, object], key: str) -> str | None:
    value = values.get(key)
    return None if value in (None, "") else str(value)


@dataclass(frozen=True)
class CatalogSettings:
    """Where the catalog lives and which inventory a recording belongs to.

    ``backend`` and ``mode`` are *names* of rows that must already exist in the
    catalog: the recording declares which board it recorded with and which
    artefacts (bitstream, registers, script) the run used. A wrong name is
    reported when the run is closed — never invented into a new row, because a
    typo that silently creates inventory is worse than a run with no link.
    """

    db_url: str
    facility: str = "Uirapuru"
    site_name: str = DEFAULT_SITE_NAME
    latitude_deg: float = DEFAULT_LATITUDE_DEG
    longitude_deg: float = DEFAULT_LONGITUDE_DEG
    elevation_m: float = DEFAULT_ELEVATION_M
    timezone: str = DEFAULT_TIMEZONE
    project_code: str = DEFAULT_PROJECT_CODE
    project_name: str = DEFAULT_PROJECT_NAME
    backend: str | None = None
    mode: str | None = None
    create_schema: bool | None = None

    @classmethod
    def from_mapping(cls, values: Mapping[str, object]) -> CatalogSettings:
        """Build the settings from the merged ``[catalog]`` configuration."""
        db_url = values.get("db_url")
        if not db_url:
            raise ValueError(
                "no catalog database URL: set [catalog] db_url, --db-url or UIRAPURU_CATALOG_DB_URL"
            )
        return cls(
            db_url=str(db_url),
            facility=_as_str(values, "facility", cls.facility),
            site_name=_as_str(values, "site_name", cls.site_name),
            latitude_deg=_as_float(values, "latitude_deg", cls.latitude_deg),
            longitude_deg=_as_float(values, "longitude_deg", cls.longitude_deg),
            elevation_m=_as_float(values, "elevation_m", cls.elevation_m),
            timezone=_as_str(values, "timezone", cls.timezone),
            project_code=_as_str(values, "project_code", cls.project_code),
            project_name=_as_str(values, "project_name", cls.project_name),
            backend=_as_optional_str(values, "backend"),
            mode=_as_optional_str(values, "mode"),
            create_schema=_as_optional_bool(values, "create_schema"),
        )

    @property
    def is_sqlite(self) -> bool:
        """Whether the URL points at a local SQLite file."""
        return make_url(self.db_url).get_backend_name() == "sqlite"


class CatalogRunRegistrar:
    """``RunRegistrarPort`` backed by the telescope catalog (ADR-0011)."""

    def __init__(
        self,
        catalog: CatalogPort,
        settings: CatalogSettings,
        *,
        log: Any | None = None,
    ) -> None:
        self._catalog = catalog
        self._settings = settings
        self._log = log
        self._facility_id: int | None = None
        self._project_id: int | None = None
        self._backend_id: int | None = None
        self._mode_id: int | None = None
        self._observer_ids: dict[str, int] = {}

    @classmethod
    def from_settings(
        cls, settings: CatalogSettings, *, log: Any | None = None
    ) -> CatalogRunRegistrar:
        """Build the registrar, creating the schema when that is appropriate.

        ``create_schema`` is tri-state: ``None`` (the default) creates the schema
        for SQLite only, ``True`` always does, ``False`` never does.
        """
        catalog = SqlCatalog(settings.db_url)
        create = settings.is_sqlite if settings.create_schema is None else settings.create_schema
        if create:
            catalog.initialize()
        return cls(catalog, settings, log=log)

    @property
    def catalog(self) -> CatalogPort:
        """The catalog this registrar writes to (inspection and tests)."""
        return self._catalog

    # ---------------------------------------------------------------- inventory

    def _ensure_facility(self) -> int:
        if self._facility_id is None:
            settings = self._settings
            site = self._catalog.ensure_site(
                name=settings.site_name,
                latitude_deg=settings.latitude_deg,
                longitude_deg=settings.longitude_deg,
                elevation_m=settings.elevation_m,
                timezone=settings.timezone,
            )
            facility = self._catalog.ensure_facility(site_id=site.id, name=settings.facility)
            self._facility_id = facility.id
        return self._facility_id

    def _ensure_project(self) -> int:
        if self._project_id is None:
            project = self._catalog.ensure_project(
                code=self._settings.project_code,
                name=self._settings.project_name,
                description="Recordings taken by uirapuru_record without a specific project.",
            )
            self._project_id = project.id
        return self._project_id

    def _ensure_observer(self, observer: str | None) -> int | None:
        """Map the observer string to a ``person`` (authorship), once per name."""
        if not observer:
            return None
        person_id = self._observer_ids.get(observer)
        if person_id is None:
            person_id = self._catalog.ensure_person(full_name=observer).id
            self._observer_ids[observer] = person_id
        return person_id

    def _backend_id_of(self) -> int | None:
        """Resolve the configured backend name once; unknown means no link.

        The link is an *enhancement* of the record: an unregistered backend or
        mode is warned about and the run is still registered, because losing the
        catalog row would lose the traceability the catalog exists for. Only a
        genuinely broken catalog (unreachable, wrong schema) is an error, and
        that one is reported by the caller that closes the run.
        """
        if self._settings.backend is None:
            return None
        if self._backend_id is None:
            try:
                backend = self._catalog.get_backend(
                    name=self._settings.backend, facility_id=self._ensure_facility()
                )
            except UnknownArtifactError as exc:
                self._warn(str(exc))
                return None
            self._backend_id = backend.id
        return self._backend_id

    def _mode_id_of(self) -> int | None:
        """Resolve the configured mode name once; unknown means no link."""
        if self._settings.mode is None:
            return None
        if self._mode_id is None:
            try:
                mode = self._catalog.get_backend_mode(
                    name=self._settings.mode, facility_id=self._ensure_facility()
                )
            except UnknownArtifactError as exc:
                self._warn(str(exc))
                return None
            self._mode_id = mode.id
        return self._mode_id

    def _warn(self, message: str) -> None:
        """Report a non-fatal problem without requiring a logger."""
        if self._log is not None:
            msg = f"catalog link not recorded: {message}"
            self._log.warning(msg)

    def _recorded_start(self, name: str, fallback: datetime) -> datetime:
        """The start already recorded for ``name``, or ``fallback`` when unknown."""
        try:
            recorded = self._catalog.get_run(name=name)
        except UnknownRunError:
            return fallback
        return recorded.utc_start or fallback

    # ---------------------------------------------------------------- recording

    def start_run(
        self,
        *,
        name: str,
        utc_start: datetime,
        observer: str | None = None,
        session_name: str | None = None,
        calibration_mode: str | None = None,
        force: bool = False,
    ) -> RunInfo:
        """Open (or update) the run of the SDHDF file being written.

        On a forced update — a calibration pass appended to an existing session
        file — the run keeps the start it already has: the run's start is the
        session start, while the pass carries the start of its own excursion.
        """
        started = self._recorded_start(name, utc_start) if force else utc_start
        draft = RunDraft(
            name=name,
            facility_id=self._ensure_facility(),
            backend_id=self._backend_id_of(),
            mode_id=self._mode_id_of(),
            session_name=session_name or name,
            project_id=self._ensure_project(),
            observer_id=self._ensure_observer(observer),
            utc_start=started,
            status=RunStatus.RUNNING,
            calibration_mode=calibration_mode,
        )
        if self._log is not None:
            msg = f"opening catalog run {name!r} (force={force})"
            self._log.info(msg)
        return self._catalog.open_run(draft, force=force)

    def recorded_run(self, *, name: str) -> RunInfo | None:
        """The run already recorded under ``name``, or ``None``.

        A missing row is not an error here: it is the normal answer for the
        first session of a name.
        """
        try:
            return self._catalog.get_run(name=name)
        except UnknownRunError:
            return None

    def start_pass(
        self,
        *,
        run_name: str,
        kind: PassKind,
        utc_start: datetime | None = None,
        n_channels: int | None = None,
        source: SourceKind | None = None,
        stream_transport: StreamTransport | None = None,
        description: str | None = None,
        force: bool = False,
    ) -> PassInfo:
        """Append a pass, numbering it after the passes already recorded."""
        ordinal = len(self._catalog.list_passes(run_name=run_name)) + 1
        draft = PassDraft(
            ordinal=ordinal,
            name=f"{kind.value}_{ordinal}",
            kind=kind,
            utc_start=utc_start,
            n_channels=n_channels,
            source=source,
            stream_transport=stream_transport,
            description=description,
        )
        return self._catalog.add_pass(run_name=run_name, draft=draft, force=force)

    def finish_run(
        self,
        *,
        name: str,
        utc_end: datetime,
        products: Sequence[ProductDraft],
        status: RunStatus | None = None,
        calibration_mode: str | None = None,
        force: bool = False,
        leave_open: bool = False,
    ) -> RunInfo:
        """Close the run, registering (merging) the products of this recording.

        ``status=None`` closes a completed session; ``ABORTED`` records a
        recording that landed no integration at all. ``leave_open`` registers
        the products and the file hash and leaves the run running, for a session
        that is one part of an observation.
        """
        run = self._catalog.close_run(
            name=name,
            utc_end=utc_end,
            products=products,
            status=status or RunStatus.COMPLETED,
            calibration_mode=calibration_mode,
            force=force,
            leave_open=leave_open,
        )
        if self._log is not None:
            verb = "left the catalog run open" if leave_open else "closed catalog run"
            msg = f"{verb} {name!r} as {run.status} with {len(products)} product(s)"
            self._log.info(msg)
        return run


def sdhdf_product_draft(output: Path, *, sdhdf_class: str, host: str | None = None) -> ProductDraft:
    """Describe the SDHDF file being written as a catalog product.

    The hash is computed here — streaming, with the catalog's own helper —
    because a product without a content hash is not traceable, and the catalog
    refuses one. The path is recorded relative to the repository root when the
    file lives inside it, so the row keeps meaning the same thing in another
    checkout of the same tree (see ``uirapuru_catalog.application.paths``).
    """
    return ProductDraft(
        kind=ProductKind.SDHDF,
        name=output.name,
        path=store_path(output),
        sha256=sha256_file(output),
        size_bytes=output.stat().st_size,
        host=host,
        sdhdf_class=sdhdf_class,
    )
