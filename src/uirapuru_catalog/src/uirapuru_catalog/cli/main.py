"""src/uirapuru_catalog/src/uirapuru_catalog/cli/main.py

``uirapuru-catalog`` — the operator entry point of the telescope catalog.

The command set follows the model (ADR-0011): ``add`` fills the inventory and
the identity rows, ``run`` drives the lifecycle of a session (open, annotate,
close with its products) and ``verify`` proves that what the catalog claims
still matches what is on disk. Nothing here reaches into SQL directly: every
command goes through :class:`~uirapuru_catalog.ports.catalog.CatalogPort`.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import tomllib
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TypeVar

import typer

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.adapters.sql.schema import (
    initialize_schema,
    schema_status,
    upgrade_schema,
)
from uirapuru_catalog.application.environment import (
    EnvironmentError,
    load_environment,
    local_environment,
)
from uirapuru_catalog.application.firmware_doc import (
    FirmwareDoc,
    FirmwareDocError,
    describe_control_software,
    load_config_profile,
    load_firmware_doc,
)
from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.session_report import (
    SessionReportError,
    load_session_report,
)
from uirapuru_catalog.application.verify import verify_products
from uirapuru_catalog.config import database_origin, resolve_db_url
from uirapuru_catalog.domain.enums import (
    BackendModel,
    CalibrationLevel,
    HashStatus,
    HostRole,
    MountType,
    PassKind,
    PointingSource,
    ProductKind,
    Role,
    RunStatus,
    SnapshotSource,
    SourceKind,
    StreamTransport,
)
from uirapuru_catalog.domain.models import (
    BackendModeDraft,
    EnvironmentDraft,
    PassDraft,
    PointingDraft,
    ProductDraft,
    RunDraft,
    SnapshotDraft,
)
from uirapuru_catalog.ports.catalog import (
    RunAlreadyClosedError,
    UnknownArtifactError,
    UnknownRunError,
)

app = typer.Typer(
    help="Uirapuru telescope catalog: inventory, runs, products and provenance.",
    no_args_is_help=True,
)
db_app = typer.Typer(help="Schema lifecycle (provision, inspect, upgrade).", no_args_is_help=True)
add_app = typer.Typer(help="Create or ensure inventory/identity rows.", no_args_is_help=True)
run_app = typer.Typer(help="Open, annotate and close observation runs.", no_args_is_help=True)
import_app = typer.Typer(
    help="Import the artefacts of a design (firmware, registers, profile, script).",
    no_args_is_help=True,
)
app.add_typer(db_app, name="db")
app.add_typer(add_app, name="add")
app.add_typer(run_app, name="run")
app.add_typer(import_app, name="import")

_DB_URL_HELP = "Database URL. Falls back to UIRAPURU_CATALOG_DB_URL, then to a local catalog.db."


def _resolve(db_url: str | None) -> str:
    """Resolve the database URL and echo where it came from."""
    url = resolve_db_url(db_url)
    typer.echo(f"database: {url}  [{database_origin(db_url)}]")
    return url


def _catalog(db_url: str | None) -> SqlCatalog:
    """Build the catalog adapter for the resolved URL."""
    return SqlCatalog(_resolve(db_url))


_E = TypeVar("_E", bound=StrEnum)


def _choice(enum_type: type[_E], value: str | None) -> _E | None:
    """Parse an optional CLI choice into its enum, with a helpful error."""
    if value is None:
        return None
    try:
        return enum_type(value)
    except ValueError:
        options = ", ".join(member.value for member in enum_type)
        message = f"unknown {enum_type.__name__} {value!r}; use one of: {options}"
        raise typer.BadParameter(message) from None


def _parse_dt(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp (``Z`` accepted) into an aware datetime."""
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


# --------------------------------------------------------------------------- #
# db
# --------------------------------------------------------------------------- #


@db_app.command("init")
def db_init(
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create the catalog tables and views (idempotent)."""
    tables = initialize_schema(_resolve(db_url))
    typer.echo(f"ok: {len(tables)} tables + the obscore view")


@db_app.command("status")
def db_status(
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Report connectivity, tables, columns, views and row counts."""
    status = schema_status(_resolve(db_url))
    typer.echo(f"dialect : {status.dialect}   database: {status.database}")
    for table in status.tables:
        mark = "ok " if table.present and not table.missing_columns else "!! "
        count = "-" if table.count is None else str(table.count)
        drift = f"  missing: {', '.join(table.missing_columns)}" if table.missing_columns else ""
        typer.echo(f"  {mark}{table.name:<22} rows={count}{drift}")
    views = ", ".join(status.views) or "-"
    typer.echo(f"views   : {views}")
    if not status.ready:
        typer.echo(
            "schema is NOT ready "
            f"(missing tables={status.missing_tables}, columns={status.missing_columns}, "
            f"views={status.missing_views})"
        )
        raise typer.Exit(code=1)
    typer.echo("schema is ready")


@db_app.command("upgrade")
def db_upgrade(
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Apply the Alembic migrations up to head."""
    url = _resolve(db_url)
    upgrade_schema(url)
    typer.echo("ok: database at head")


# --------------------------------------------------------------------------- #
# add
# --------------------------------------------------------------------------- #


@add_app.command("site")
def add_site(
    name: str = typer.Option(..., help="Site name, e.g. 'Uirapuru'."),
    latitude: float = typer.Option(..., help="Geodetic latitude in degrees (+N)."),
    longitude: float = typer.Option(..., help="Geodetic longitude in degrees (+E)."),
    elevation: float = typer.Option(..., help="Elevation above the ellipsoid in metres."),
    timezone: str = typer.Option("America/Fortaleza", help="IANA time zone of the site."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or return) a site with its geographic parameters."""
    site = _catalog(db_url).ensure_site(
        name=name,
        latitude_deg=latitude,
        longitude_deg=longitude,
        elevation_m=elevation,
        timezone=timezone,
    )
    typer.echo(f"site_id={site.id}  {site.name}  lat={site.latitude_deg}  lon={site.longitude_deg}")


@add_app.command("facility")
def add_facility(
    name: str = typer.Option(..., help="Facility name, e.g. 'Uirapuru'."),
    site_id: int = typer.Option(..., help="Site the facility is installed at."),
    kind: str = typer.Option("telescope", help="telescope | array | outrigger."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or return) a facility (telescope) at a site."""
    facility = _catalog(db_url).ensure_facility(site_id=site_id, name=name, kind=kind)
    typer.echo(f"facility_id={facility.id}  {facility.name}  site_id={facility.site_id}")


@add_app.command("project")
def add_project(
    code: str = typer.Option(..., help="Short code, maps to primary_header.PROJECT_ID."),
    name: str = typer.Option(..., help="Project name."),
    description: str | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or return) a science project."""
    project = _catalog(db_url).ensure_project(code=code, name=name, description=description)
    typer.echo(f"project_id={project.id}  {project.code}  {project.name}")


@add_app.command("person")
def add_person(
    full_name: str = typer.Option(..., help="Full name (authorship)."),
    email: str | None = typer.Option(None),
    institution: str | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or return) a person."""
    person = _catalog(db_url).ensure_person(
        full_name=full_name, email=email, institution=institution
    )
    typer.echo(f"person_id={person.id}  {person.full_name}")


@add_app.command("account")
def add_account(
    person_id: int = typer.Option(..., help="Person the account belongs to."),
    username: str = typer.Option(..., help="Login name (GUI)."),
    role: str = typer.Option("scientist", help="operator | scientist | admin."),
    os_user: str | None = typer.Option(None, help="Machine/OS user name, when used."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or return) an access account for a person."""
    try:
        account_role = Role(role)
    except ValueError:
        message = f"unknown role {role!r}; use operator, scientist or admin"
        raise typer.BadParameter(message) from None
    account = _catalog(db_url).ensure_account(
        person_id=person_id, username=username, role=account_role, os_user=os_user
    )
    typer.echo(f"account_id={account.id}  {account.username}  role={account.role}")


@add_app.command("antenna")
def add_antenna(
    facility_id: int = typer.Option(..., help="Facility the antenna belongs to."),
    name: str = typer.Option(..., help="Antenna name, e.g. 'UIRAPURU-3.2'."),
    mount_type: str | None = typer.Option(None, help="fixed | alt-az | equatorial."),
    aperture_m: float | None = typer.Option(None, help="Aperture diameter in metres."),
    feed_count: int | None = typer.Option(None, help="Number of feeds."),
    notes: str | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or complete) an antenna of a facility."""
    mount = _choice(MountType, mount_type)
    antenna = _catalog(db_url).ensure_antenna(
        facility_id=facility_id,
        name=name,
        mount_type=mount,
        aperture_m=aperture_m,
        feed_count=feed_count,
        notes=notes,
    )
    typer.echo(
        f"antenna_id={antenna.id}  {antenna.name}  mount={antenna.mount_type or '-'}  "
        f"aperture_m={antenna.aperture_m if antenna.aperture_m is not None else '-'}"
    )


@add_app.command("feed")
def add_feed(
    antenna_id: int = typer.Option(..., help="Antenna the feed belongs to."),
    label: str = typer.Option(..., help="Feed label, e.g. 'HORN_01' or 'beam_0'."),
    position_x_m: float | None = typer.Option(None, help="Feed position, x (m)."),
    position_y_m: float | None = typer.Option(None, help="Feed position, y (m)."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or complete) a feed of an antenna."""
    feed = _catalog(db_url).ensure_feed(
        antenna_id=antenna_id,
        label=label,
        position_x_m=position_x_m,
        position_y_m=position_y_m,
    )
    typer.echo(f"feed_id={feed.id}  antenna_id={feed.antenna_id}  {feed.label}")


@add_app.command("receiver")
def add_receiver(
    facility_id: int = typer.Option(..., help="Facility the receiver belongs to."),
    name: str = typer.Option(..., help="Receiver name, e.g. 'UIRAPURU_REC_01'."),
    antenna_id: int | None = typer.Option(None, help="Antenna it is mounted on."),
    band_label: str | None = typer.Option(None, help="Band label, e.g. 'band_0'."),
    polarisation_type: str | None = typer.Option(None, help="e.g. 'HH+VV'."),
    n_feeds: int | None = typer.Option(None),
    n_polarisations: int | None = typer.Option(None),
    tsys_k: float | None = typer.Option(None, help="System temperature in kelvin."),
    diagram_path: Path | None = typer.Option(None, help="Schematic (DIAGRAM_FILE)."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or complete) the current version of a receiver."""
    receiver = _catalog(db_url).ensure_receiver(
        facility_id=facility_id,
        name=name,
        antenna_id=antenna_id,
        band_label=band_label,
        polarisation_type=polarisation_type,
        n_feeds=n_feeds,
        n_polarisations=n_polarisations,
        tsys_k=tsys_k,
        diagram_path=None if diagram_path is None else str(diagram_path),
        diagram_sha256=(
            None
            if diagram_path is None or not diagram_path.is_file()
            else sha256_file(diagram_path)
        ),
    )
    typer.echo(
        f"receiver_id={receiver.id}  {receiver.name}  band={receiver.band_label or '-'}  "
        f"pols={receiver.n_polarisations if receiver.n_polarisations is not None else '-'}"
    )


@add_app.command("backend")
def add_backend(
    facility_id: int = typer.Option(..., help="Facility the backend belongs to."),
    name: str = typer.Option(..., help="Backend name, e.g. 'skarab_01'."),
    model: str | None = typer.Option(None, help="skarab | usrp | callisto | sdr | other."),
    serial: str | None = typer.Option(None, help="Board serial, e.g. 'SKARAB-01'."),
    hw_platform: str | None = typer.Option(None, help="e.g. 'SKARAB:xc7vx690t'."),
    adc_variant: str | None = typer.Option(None, help="adc | ddc."),
    connection_type: str | None = typer.Option(None, help="1GbE | 40GbE | serial | PCIe."),
    notes: str | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or complete) a backend board."""
    board_model = _choice(BackendModel, model)
    backend = _catalog(db_url).ensure_backend(
        facility_id=facility_id,
        name=name,
        model=board_model,
        serial=serial,
        hw_platform=hw_platform,
        adc_variant=adc_variant,
        connection_type=connection_type,
        notes=notes,
    )
    typer.echo(
        f"backend_id={backend.id}  {backend.name}  model={backend.model or '-'}  "
        f"serial={backend.serial or '-'}"
    )


@add_app.command("host")
def add_host(
    facility_id: int = typer.Option(..., help="Facility the machine belongs to."),
    hostname: str = typer.Option(..., help="Machine name, e.g. 'bingo-01'."),
    role: str = typer.Option(..., help="control | acquisition | storage | monitor."),
    ip_1gbe: str | None = typer.Option(None),
    ip_40gbe: str | None = typer.Option(None),
    mac: str | None = typer.Option(None),
    serial_device: str | None = typer.Option(None, help="/dev/tty... of the board console."),
    os: str | None = typer.Option(None),
    notes: str | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Create (or complete) a machine of the installation."""
    host_role = _host_role(role)
    host = _catalog(db_url).ensure_host(
        facility_id=facility_id,
        hostname=hostname,
        role=host_role,
        ip_1gbe=ip_1gbe,
        ip_40gbe=ip_40gbe,
        mac=mac,
        serial_device=serial_device,
        os=os,
        notes=notes,
    )
    typer.echo(f"host_id={host.id}  {host.hostname}  role={host.role}  ip={host.ip_1gbe or '-'}")


def _host_role(role: str) -> HostRole:
    """Parse the required host role."""
    parsed = _choice(HostRole, role)
    assert parsed is not None
    return parsed


def _firmware_sha(catalog: SqlCatalog, key: str) -> str:
    """Accept a content hash *or* a design name and return the hash."""
    try:
        return catalog.get_firmware(sha256=key).sha256
    except UnknownArtifactError:
        return catalog.get_firmware(name=key).sha256


def _script_sha(catalog: SqlCatalog, key: str) -> str:
    """Accept a content hash *or* a script name and return the hash."""
    try:
        return catalog.get_control_software(sha256=key).sha256
    except UnknownArtifactError:
        return catalog.get_control_software(name=key).sha256


@add_app.command("mode")
def add_mode(
    facility_id: int = typer.Option(..., help="Facility the mode belongs to."),
    name: str = typer.Option(..., help="Mode name, e.g. 'uirapuru_decimation8_1k'."),
    firmware: str = typer.Option(..., help="Bitstream sha256 or design name."),
    script: str = typer.Option(..., help="Control software sha256 or script name."),
    profile: list[str] = typer.Option(
        None, "--profile", help="Configuration profile name/hash (repeatable)."
    ),
    backend_model: str | None = typer.Option(None, help="Backend family this mode targets."),
    description: str | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Define a backend mode from artefacts that are already registered."""
    catalog = _catalog(db_url)
    firmware_sha = _firmware_sha(catalog, firmware)
    mode = catalog.define_backend_mode(
        BackendModeDraft(
            facility_id=facility_id,
            name=name,
            firmware_sha256=firmware_sha,
            register_map_sha256="",  # taken from the firmware, which is unique
            control_software_sha256=_script_sha(catalog, script),
            backend_model=backend_model,
            profiles=tuple(profile or ()),
            description=description,
        )
    )
    names = ",".join(mode.profile_names) or "-"
    typer.echo(
        f"mode_id={mode.id}  {mode.name}  firmware={mode.firmware_sha256[:12]}  "
        f"script={mode.control_software_sha256[:12]}  profiles={names}"
    )


# --------------------------------------------------------------------------- #
# import
# --------------------------------------------------------------------------- #


def _import_firmware(catalog: SqlCatalog, doc: Path, *, verify: bool) -> FirmwareDoc:
    """Register the firmware and the register map described by ``doc``."""
    try:
        firmware_doc = load_firmware_doc(doc, verify_bitstream=verify)
    except FirmwareDocError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc
    image = catalog.register_firmware(firmware_doc.firmware)
    register_map = catalog.register_register_map(firmware_doc.register_map)
    if not verify:
        typer.echo("warning: the bitstream hash was taken from the document (not recomputed)")
    elif not firmware_doc.bitstream_checked:
        typer.echo("note: the .fpg is not reachable here; the documented hash was used")
    typer.echo(f"firmware_id={image.id}  {image.name}  sha256={image.sha256}")
    typer.echo(
        f"register_map_id={register_map.id}  registers={register_map.register_count}  "
        f"sha256={register_map.sha256[:12]}"
    )
    return firmware_doc


@import_app.command("firmware")
def import_firmware(
    doc: Path = typer.Option(..., "--doc", help="Register documentation of a .fpg."),
    no_verify: bool = typer.Option(
        False, help="Do not recompute the .fpg hash (the document is trusted as it is)."
    ),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Import a bitstream and its register documentation."""
    _import_firmware(_catalog(db_url), doc, verify=not no_verify)


@import_app.command("profile")
def import_profile(
    path: Path = typer.Option(..., "--path", help="Runtime configuration (<design>.config.yaml)."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Import a runtime configuration profile."""
    draft = load_config_profile(path)
    profile = _catalog(db_url).register_config_profile(draft)
    typer.echo(f"profile_id={profile.id}  {profile.name}  sha256={profile.sha256[:12]}")


@import_app.command("script")
def import_script(
    path: Path = typer.Option(..., "--path", help="Control script (py2.7 + casperfpga)."),
    version: str | None = typer.Option(None, help="Version label of the script."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Import a control script."""
    draft = describe_control_software(path, version=version)
    software = _catalog(db_url).register_control_software(draft)
    typer.echo(
        f"software_id={software.id}  {software.name}  sha256={software.sha256[:12]}  "
        f"python={software.python_version or '-'}"
    )


@import_app.command("design")
def import_design(
    name: str = typer.Option(..., help="Mode name to define, e.g. 'uirapuru_decimation8_1k'."),
    facility_id: int = typer.Option(..., help="Facility the mode belongs to."),
    doc: Path = typer.Option(..., "--doc", help="Register documentation of the .fpg."),
    script: Path = typer.Option(..., "--script", help="Control script of the design."),
    config: Path | None = typer.Option(None, "--config", help="Runtime configuration file."),
    version: str | None = typer.Option(None, help="Version label of the script."),
    description: str | None = typer.Option(None),
    no_verify: bool = typer.Option(False, help="Do not recompute the .fpg hash."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Import a whole design and define its backend mode in one step."""
    catalog = _catalog(db_url)
    firmware_doc = _import_firmware(catalog, doc, verify=not no_verify)
    software = catalog.register_control_software(describe_control_software(script, version=version))
    typer.echo(f"software_id={software.id}  {software.name}  sha256={software.sha256[:12]}")
    profiles: tuple[str, ...] = ()
    if config is not None:
        profile = catalog.register_config_profile(load_config_profile(config))
        profiles = (profile.name,)
        typer.echo(f"profile_id={profile.id}  {profile.name}  sha256={profile.sha256[:12]}")
    mode = catalog.define_backend_mode(
        BackendModeDraft(
            facility_id=facility_id,
            name=name,
            firmware_sha256=firmware_doc.firmware.sha256,
            register_map_sha256="",  # taken from the firmware
            control_software_sha256=software.sha256,
            profiles=profiles,
            description=description,
        )
    )
    names = ",".join(mode.profile_names) or "-"
    typer.echo(
        f"mode_id={mode.id}  {mode.name}  firmware={mode.firmware_sha256[:12]}  "
        f"script={mode.control_software_sha256[:12]}  profiles={names}"
    )


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #


def _plan_snapshot(plan_path: Path) -> tuple[str, dict[str, object]]:
    """Read a plan (TOML) and return its digest and JSON-able snapshot."""
    raw = plan_path.read_bytes()
    return sha256_file(plan_path), dict(tomllib.loads(raw.decode("utf-8")))


@run_app.command("open")
def run_open(
    name: str = typer.Option(..., help="Run name (session/file name)."),
    facility_id: int = typer.Option(..., help="Facility the observation belongs to."),
    plan: Path | None = typer.Option(None, help="Observation plan (observation.toml)."),
    session_name: str | None = typer.Option(None, help="Session the run belongs to."),
    project_id: int | None = typer.Option(None),
    observer_id: int | None = typer.Option(None, help="Person observing."),
    operator_id: int | None = typer.Option(None, help="Account operating the session."),
    utc_start: str | None = typer.Option(None, help="ISO-8601 start (UTC)."),
    calibration_mode: str | None = typer.Option(None, help="Initial CALIBRATION_MODE."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Open (or update) a run; the plan is stored as a hashed snapshot."""
    catalog = _catalog(db_url)
    request_id = None
    plan_sha256 = None
    if plan is not None:
        digest, snapshot = _plan_snapshot(plan)
        plan_sha256 = digest
        request = catalog.ensure_request(
            name=name,
            plan_sha256=digest,
            plan=snapshot,
            session_name=session_name,
            project_id=project_id,
        )
        request_id = request.id
    draft = RunDraft(
        name=name,
        facility_id=facility_id,
        session_name=session_name,
        project_id=project_id,
        request_id=request_id,
        observer_id=observer_id,
        operator_id=operator_id,
        utc_start=_parse_dt(utc_start),
        status=RunStatus.RUNNING,
        calibration_mode=calibration_mode,
        plan_sha256=plan_sha256,
    )
    try:
        run = catalog.open_run(draft)
    except RunAlreadyClosedError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"run_id={run.id}  {run.name}  status={run.status}  plan={plan_sha256 or '-'}")


@run_app.command("pass")
def run_pass(
    run_name: str = typer.Option(..., "--run", help="Run to append the pass to."),
    ordinal: int = typer.Option(..., help="Order of the pass inside the run (1-based)."),
    kind: str = typer.Option("sky", help="sky | hot | warm | cold | noise."),
    name: str | None = typer.Option(None, help="Pass name (defaults to the run name)."),
    duration_s: float | None = typer.Option(None),
    calibration_mode: str | None = typer.Option(None),
    source: str | None = typer.Option(None, help="bram | spead."),
    transport: str | None = typer.Option(None, help="udp | unix."),
    decimation: int | None = typer.Option(None),
    integration: int | None = typer.Option(None),
    n_fft: int | None = typer.Option(None),
    n_channels: int | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Append an observing pass (the ``[[observations]]`` series)."""
    try:
        pass_kind = PassKind(kind)
        pass_source = SourceKind(source) if source else None
        pass_transport = StreamTransport(transport) if transport else None
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    draft = PassDraft(
        ordinal=ordinal,
        name=name or run_name,
        kind=pass_kind,
        duration_s=duration_s,
        calibration_mode=calibration_mode,
        source=pass_source,
        stream_transport=pass_transport,
        decimation=decimation,
        integration=integration,
        n_fft=n_fft,
        n_channels=n_channels,
    )
    try:
        added = _catalog(db_url).add_pass(run_name=run_name, draft=draft)
    except (RunAlreadyClosedError, UnknownRunError) as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"pass_id={added.id}  ordinal={added.ordinal}  kind={added.kind}")


def _product_drafts(entries: list[str], host: str | None, calib_level: int) -> list[ProductDraft]:
    """Turn ``KIND:PATH`` entries into hashed product drafts."""
    drafts: list[ProductDraft] = []
    for entry in entries:
        kind_text, _, path_text = entry.partition(":")
        if not path_text:
            raise typer.BadParameter(f"expected KIND:PATH, got {entry!r}")
        try:
            kind = ProductKind(kind_text)
        except ValueError:
            raise typer.BadParameter(f"unknown product kind {kind_text!r}") from None
        path = Path(path_text)
        if not path.is_file():
            raise typer.BadParameter(f"product file not found: {path}")
        drafts.append(
            ProductDraft(
                kind=kind,
                name=path.name,
                path=str(path),
                sha256=sha256_file(path),
                size_bytes=path.stat().st_size,
                host=host,
                calib_level=CalibrationLevel(calib_level),
            )
        )
    return drafts


@run_app.command("close")
def run_close(
    run_name: str = typer.Option(..., "--run", help="Run to close."),
    product: list[str] = typer.Option(
        [], "--product", help="A product to register, as KIND:PATH (repeatable)."
    ),
    utc_end: str | None = typer.Option(None, help="ISO-8601 end (defaults to now)."),
    calibration_mode: str | None = typer.Option(None, help="Final CALIBRATION_MODE."),
    calib_level: int = typer.Option(0, help="Calibration level of the products (0-3)."),
    host: str | None = typer.Option(None, help="Host holding the products."),
    force: bool = typer.Option(False, "--re-register", help="Re-register a closed run."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Close a run and register (merging) its products."""
    drafts = _product_drafts(list(product), host, calib_level)
    try:
        run = _catalog(db_url).close_run(
            name=run_name,
            utc_end=_parse_dt(utc_end) or datetime.now(UTC),
            products=drafts,
            calibration_mode=calibration_mode,
            force=force,
        )
    except (RunAlreadyClosedError, UnknownRunError) as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        f"run_id={run.id}  {run.name}  status={run.status}  products={len(drafts)}  "
        f"sdhdf={run.sdhdf_sha256 or '-'}"
    )


@run_app.command("show")
def run_show(
    run_name: str = typer.Option(..., "--run"),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Show one run with its passes and products."""
    catalog = _catalog(db_url)
    try:
        run = catalog.get_run(name=run_name)
    except UnknownRunError as exc:
        typer.echo(f"not found: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"name       : {run.name}")
    typer.echo(f"status     : {run.status}   calib_level={run.calib_level}")
    typer.echo(f"utc        : {run.utc_start} -> {run.utc_end}")
    typer.echo(f"calibration: {run.calibration_mode or '-'}")
    typer.echo(f"sdhdf      : {run.sdhdf_path or '-'}  {run.sdhdf_sha256 or '-'}")
    for item in catalog.list_passes(run_name=run.name):
        typer.echo(f"  pass {item.ordinal}: {item.name}  kind={item.kind}")
    for report in catalog.list_session_reports(run_name=run.name):
        typer.echo(
            f"  report {report.status or '?':<8} exit={report.exit_code} "
            f"packets={report.packets} rate={report.rate_mb_s} MB/s  {report.path}"
        )
    for pointing in catalog.list_pointing(run_name=run.name):
        typer.echo(
            f"  pointing {pointing.source:<10} pass={pointing.pass_id} utc={pointing.utc} "
            f"ra={pointing.ra_deg} dec={pointing.dec_deg}"
        )
    environment = catalog.get_environment(run_name=run.name)
    if environment is not None:
        typer.echo(
            f"  environment {environment.host}  {environment.os}  python={environment.python} "
            f"numpy={environment.numpy_version} hdf5={environment.hdf_version}"
        )
    snapshots = catalog.list_snapshots(run_name=run.name)
    if snapshots:
        newest = snapshots[0]
        typer.echo(
            f"  snapshot {newest.source} profile={newest.profile_id} "
            f"sha={newest.profile_sha256 or '-'} effective={'yes' if newest.effective else 'no'}"
        )
    for product in catalog.list_products(run_name=run.name):
        typer.echo(
            f"  product {product.kind:<9} {product.name:<28} {product.sha256[:12]}  {product.path}"
        )


def _json_object(path: Path) -> dict[str, object]:
    """Read a JSON object from disk, with a CLI-friendly error."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        message = f"{path}: cannot be read ({exc})"
        raise typer.BadParameter(message) from None
    except json.JSONDecodeError as exc:
        message = f"{path}: not valid JSON ({exc})"
        raise typer.BadParameter(message) from None
    if not isinstance(document, dict):
        raise typer.BadParameter(f"{path}: expected an object at the top level")
    return document


def _one(enum_type: type[_E], value: str) -> _E:
    """Parse a required CLI choice (the optional variant is :func:`_choice`)."""
    parsed = _choice(enum_type, value)
    if parsed is None:  # pragma: no cover - the value is never None here
        raise typer.BadParameter(f"missing {enum_type.__name__}")
    return parsed


@run_app.command("snapshot")
def run_snapshot(
    run_name: str = typer.Option(..., "--run", help="Run the snapshot belongs to."),
    resolved: Path = typer.Option(..., help="JSON of the configuration that was written."),
    effective: Path | None = typer.Option(None, help="JSON read back from the board."),
    profile: str | None = typer.Option(None, help="Config profile the values came from."),
    source: str = typer.Option("merged", help="merged | device_readback."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Record what was programmed on the board (and what it read back)."""
    draft = SnapshotDraft(
        resolved=_json_object(resolved),
        effective=None if effective is None else _json_object(effective),
        source=_one(SnapshotSource, source),
        profile_name=profile,
    )
    try:
        snapshot = _catalog(db_url).record_snapshot(run_name=run_name, draft=draft)
    except (UnknownRunError, UnknownArtifactError) as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        f"snapshot_id={snapshot.id}  source={snapshot.source}  profile={snapshot.profile_id}  "
        f"sha={snapshot.profile_sha256 or '-'}  keys={len(snapshot.resolved)}"
    )


@run_app.command("report")
def run_report(
    run_name: str = typer.Option(..., "--run", help="Run the report belongs to."),
    path: Path = typer.Option(..., help="Session report, as written by the session (JSON)."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Record a session report (``data/sessao_<UTC>.json``)."""
    try:
        document = load_session_report(path)
    except SessionReportError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    try:
        report = _catalog(db_url).add_session_report(run_name=run_name, draft=document.draft)
    except UnknownRunError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        f"report_id={report.id}  status={report.status or '-'}  exit={report.exit_code}  "
        f"packets={report.packets}  rate={report.rate_mb_s} MB/s"
    )


@run_app.command("pointing")
def run_pointing(
    run_name: str = typer.Option(..., "--run", help="Run the pointing belongs to."),
    source: str = typer.Option("plan", help="plan | tracker | file_cache."),
    pass_ordinal: int | None = typer.Option(None, "--pass", help="Pass of the run (ordinal)."),
    utc: str | None = typer.Option(None, help="ISO-8601 time of the pointing (UTC)."),
    ra: float | None = typer.Option(None, help="Right ascension (deg)."),
    dec: float | None = typer.Option(None, help="Declination (deg)."),
    alt: float | None = typer.Option(None, help="Altitude (deg)."),
    az: float | None = typer.Option(None, help="Azimuth (deg)."),
    epoch: str | None = typer.Option(None, help="Coordinate epoch, e.g. J2000."),
    feed_id: int | None = typer.Option(None, help="Feed the pointing applies to."),
    anchor: Path | None = typer.Option(None, help="File the pointing came from (hashed)."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Record one pointing: the plan of a pass, a tracker sample or a cache."""
    if anchor is not None and not anchor.is_file():
        raise typer.BadParameter(f"anchor file not found: {anchor}")
    draft = PointingDraft(
        source=_one(PointingSource, source),
        utc=_parse_dt(utc),
        ordinal=pass_ordinal,
        feed_id=feed_id,
        ra_deg=ra,
        dec_deg=dec,
        alt_deg=alt,
        az_deg=az,
        epoch=epoch,
        anchor_sha256=None if anchor is None else sha256_file(anchor),
    )
    try:
        pointing = _catalog(db_url).add_pointing(run_name=run_name, draft=draft)
    except (UnknownRunError, UnknownArtifactError) as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(
        f"pointing_id={pointing.id}  source={pointing.source}  pass={pointing.pass_id}  "
        f"ra={pointing.ra_deg}  dec={pointing.dec_deg}"
    )


@run_app.command("environment")
def run_environment(
    run_name: str = typer.Option(..., "--run", help="Run the environment belongs to."),
    document: Path | None = typer.Option(
        None, "--json", help="Environment document written by the control host."
    ),
    probe: bool = typer.Option(
        False,
        "--probe",
        help="Fill what is still missing from the host running this command.",
    ),
    host: str | None = typer.Option(None),
    os_name: str | None = typer.Option(None, "--os", help="Distribution, e.g. 'Ubuntu 24.04'."),
    kernel: str | None = typer.Option(None),
    cpu: str | None = typer.Option(None),
    python: str | None = typer.Option(None, help="python version string."),
    gcc: str | None = typer.Option(None),
    hdf: str | None = typer.Option(None, "--hdf", help="HDF5 library version."),
    numpy: str | None = typer.Option(None),
    astropy: str | None = typer.Option(None),
    software: str | None = typer.Option(None, help="Acquisition software name (script key)."),
    software_hash: str | None = typer.Option(None, help="sha256 of the acquisition software."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Record the software environment of the run (document, probe, or both)."""
    recorded = EnvironmentDraft()
    if document is not None:
        try:
            recorded = load_environment(document).draft
        except EnvironmentError as exc:
            typer.echo(f"refused: {exc}", err=True)
            raise typer.Exit(code=1) from None
    if probe:
        # the probe answers for the host running *this* command; the document
        # (the control host's own record) always wins over it
        local = local_environment()
        recorded = EnvironmentDraft(
            host=recorded.host or local.host,
            os=recorded.os or local.os,
            kernel=recorded.kernel or local.kernel,
            cpu=recorded.cpu or local.cpu,
            python=recorded.python or local.python,
            gcc=recorded.gcc or local.gcc,
            hdf_version=recorded.hdf_version or local.hdf_version,
            numpy_version=recorded.numpy_version or local.numpy_version,
            astropy_version=recorded.astropy_version or local.astropy_version,
            acquisition_software_name=recorded.acquisition_software_name,
            acquisition_software_hash=recorded.acquisition_software_hash,
            other_python=recorded.other_python,
            other_c=recorded.other_c,
        )
    draft = EnvironmentDraft(
        host=host or recorded.host,
        os=os_name or recorded.os,
        kernel=kernel or recorded.kernel,
        cpu=cpu or recorded.cpu,
        python=python or recorded.python,
        gcc=gcc or recorded.gcc,
        hdf_version=hdf or recorded.hdf_version,
        numpy_version=numpy or recorded.numpy_version,
        astropy_version=astropy or recorded.astropy_version,
        acquisition_software_name=software or recorded.acquisition_software_name,
        acquisition_software_hash=software_hash or recorded.acquisition_software_hash,
        other_python=recorded.other_python,
        other_c=recorded.other_c,
    )
    try:
        environment = _catalog(db_url).record_environment(run_name=run_name, draft=draft)
    except UnknownRunError as exc:
        typer.echo(f"refused: {exc}", err=True)
        raise typer.Exit(code=1) from None
    link = "-"
    if environment.acquisition_software_id is not None:
        link = str(environment.acquisition_software_id)
    typer.echo(
        f"env_id={environment.id}  host={environment.host}  os={environment.os}  "
        f"python={environment.python}  numpy={environment.numpy_version}  "
        f"hdf5={environment.hdf_version}  software={link}"
    )


# --------------------------------------------------------------------------- #
# listings and verification
# --------------------------------------------------------------------------- #


@app.command("runs")
def list_runs(
    facility_id: int | None = typer.Option(None),
    limit: int | None = typer.Option(None),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """List the cataloged runs, newest first."""
    runs = _catalog(db_url).list_runs(facility_id=facility_id, limit=limit)
    if not runs:
        typer.echo("no runs")
        return
    typer.echo(f"{'name':<32} {'status':<10} {'utc_start':<26} {'passes':<7} sdhdf")
    for run in runs:
        typer.echo(
            f"{run.name:<32} {run.status!s:<10} {run.utc_start!s:<26} "
            f"{run.n_passes if run.n_passes is not None else '-':<7} "
            f"{(run.sdhdf_sha256 or '-')[:12]}"
        )


@app.command("products")
def list_products(
    run_name: str | None = typer.Option(None, "--run"),
    kind: str | None = typer.Option(None, help="sdhdf | bitstream | netcdf | ..."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """List the registered products."""
    kind_filter = ProductKind(kind) if kind else None
    products = _catalog(db_url).list_products(run_name=run_name, kind=kind_filter)
    if not products:
        typer.echo("no products")
        return
    for product in products:
        size = f"{product.size_bytes} B" if product.size_bytes else "-"
        typer.echo(
            f"{product.run_name or '-':<28} {product.kind!s:<9} {product.name:<30} "
            f"{product.sha256[:12]}  {size:<12} {product.path}"
        )


@app.command("inventory")
def show_inventory(
    facility_id: int | None = typer.Option(None, help="Only this facility."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Print the installed hardware: antennas, receivers, backends, hosts."""
    catalog = _catalog(db_url)
    for antenna in catalog.list_antennas(facility_id=facility_id):
        aperture = f"{antenna.aperture_m} m" if antenna.aperture_m else "-"
        typer.echo(
            f"antenna   [{antenna.id}] {antenna.name:<24} mount={antenna.mount_type or '-':<12} "
            f"aperture={aperture}"
        )
    for receiver in catalog.list_receivers(facility_id=facility_id):
        typer.echo(
            f"receiver  [{receiver.id}] {receiver.name:<24} band={receiver.band_label or '-':<8} "
            f"pols={receiver.n_polarisations if receiver.n_polarisations is not None else '-'}"
        )
    for backend in catalog.list_backends(facility_id=facility_id):
        typer.echo(
            f"backend   [{backend.id}] {backend.name:<24} model={backend.model or '-':<8} "
            f"serial={backend.serial or '-'}"
        )
    for host in catalog.list_hosts(facility_id=facility_id):
        typer.echo(
            f"host      [{host.id}] {host.hostname:<24} role={host.role:<12} "
            f"ip={host.ip_1gbe or '-'}"
        )


@app.command("artefacts")
def list_artefacts(
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Print the registered bitstreams, control scripts and profiles."""
    catalog = _catalog(db_url)
    for image in catalog.list_firmware():
        typer.echo(
            f"firmware  {image.sha256[:12]}  {image.name:<32} hw={image.hw_sys or '-':<18} "
            f"registers={image.register_map_sha256[:12] if image.register_map_sha256 else '-'}"
        )
    for software in catalog.list_control_software():
        typer.echo(
            f"script    {software.sha256[:12]}  {software.name:<32} "
            f"python={software.python_version or '-'}"
        )
    for profile in catalog.list_config_profiles():
        typer.echo(f"profile   {profile.sha256[:12]}  {profile.name}")


@app.command("modes")
def list_modes(
    facility_id: int | None = typer.Option(None, help="Only this facility."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """List the backend modes: which bitstream, registers and script they bind."""
    modes = _catalog(db_url).list_backend_modes(facility_id=facility_id)
    if not modes:
        typer.echo("no modes")
        return
    for mode in modes:
        typer.echo(
            f"{mode.name:<28} firmware={mode.firmware_sha256[:12]} "
            f"registers={mode.register_map_sha256[:12]} "
            f"script={mode.control_software_sha256[:12]} "
            f"profiles={','.join(mode.profile_names) or '-'}"
        )


@app.command("verify")
def verify(
    run_name: str | None = typer.Option(None, "--run", help="Limit to one run."),
    kind: str | None = typer.Option(None, help="Limit to one product kind."),
    rehash: bool = typer.Option(
        False,
        help="Fill hashes that were never recorded (never overwrites a mismatch).",
    ),
    no_cache_check: bool = typer.Option(False, help="Skip the run cache cross-check."),
    db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP),
) -> None:
    """Check every recorded product against the file on disk."""
    kind_filter = ProductKind(kind) if kind else None
    report = verify_products(
        _catalog(db_url),
        run_name=run_name,
        only_kind=kind_filter,
        rehash=rehash,
        check_run_cache=not no_cache_check,
    )
    if not report.checks:
        typer.echo("nothing to verify")
        return
    for check in report.checks:
        marker = "ok  " if check.status is HashStatus.OK else "!!  "
        detail = ""
        if check.status is HashStatus.MISMATCH:
            detail = (
                f" recorded={check.expected_sha256[:12]} on-disk={str(check.actual_sha256)[:12]}"
            )
        typer.echo(
            f"  {marker}{check.status:<11} {check.run_name:<24} {check.kind:<10} "
            f"{check.name}{detail}"
        )
    summary = ", ".join(f"{status}={count}" for status, count in sorted(report.by_status.items()))
    typer.echo(f"summary: {summary} (rehashed={report.rehashed})")
    if not report.ok:
        raise typer.Exit(code=1)


if __name__ == "__main__":  # pragma: no cover - exercised through the console script
    app()
