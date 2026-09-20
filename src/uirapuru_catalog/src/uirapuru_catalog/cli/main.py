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

import tomllib
from datetime import UTC, datetime
from pathlib import Path

import typer

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.adapters.sql.schema import (
    initialize_schema,
    schema_status,
    upgrade_schema,
)
from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.verify import verify_products
from uirapuru_catalog.config import database_origin, resolve_db_url
from uirapuru_catalog.domain.enums import (
    CalibrationLevel,
    HashStatus,
    PassKind,
    ProductKind,
    Role,
    RunStatus,
    SourceKind,
    StreamTransport,
)
from uirapuru_catalog.domain.models import PassDraft, ProductDraft, RunDraft
from uirapuru_catalog.ports.catalog import RunAlreadyClosedError, UnknownRunError

app = typer.Typer(
    help="Uirapuru telescope catalog: inventory, runs, products and provenance.",
    no_args_is_help=True,
)
db_app = typer.Typer(help="Schema lifecycle (provision, inspect, upgrade).", no_args_is_help=True)
add_app = typer.Typer(help="Create or ensure inventory/identity rows.", no_args_is_help=True)
run_app = typer.Typer(help="Open, annotate and close observation runs.", no_args_is_help=True)
app.add_typer(db_app, name="db")
app.add_typer(add_app, name="add")
app.add_typer(run_app, name="run")

_DB_URL_HELP = (
    "Database URL. Falls back to UIRAPURU_CATALOG_DB_URL, then to the deprecated "
    "BINGO_SDHDF_FILES_DB_URL, then to a local catalog.db."
)


def _resolve(db_url: str | None) -> str:
    """Resolve the database URL and echo where it came from."""
    url = resolve_db_url(db_url)
    typer.echo(f"database: {url}  [{database_origin(db_url)}]")
    return url


def _catalog(db_url: str | None) -> SqlCatalog:
    """Build the catalog adapter for the resolved URL."""
    return SqlCatalog(_resolve(db_url))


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
def db_init(db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP)) -> None:
    """Create the catalog tables and views (idempotent)."""
    tables = initialize_schema(_resolve(db_url))
    typer.echo(f"ok: {len(tables)} tables + the obscore view")


@db_app.command("status")
def db_status(db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP)) -> None:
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
def db_upgrade(db_url: str | None = typer.Option(None, "--db-url", help=_DB_URL_HELP)) -> None:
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
    for product in catalog.list_products(run_name=run.name):
        typer.echo(
            f"  product {product.kind:<9} {product.name:<28} {product.sha256[:12]}  {product.path}"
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
            f"{run.name:<32} {str(run.status):<10} {str(run.utc_start):<26} "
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
            f"{product.run_name or '-':<28} {str(product.kind):<9} {product.name:<30} "
            f"{product.sha256[:12]}  {size:<12} {product.path}"
        )


@app.command("verify")
def verify(
    run_name: str | None = typer.Option(None, "--run", help="Limit to one run."),
    kind: str | None = typer.Option(None, help="Limit to one product kind."),
    rehash: bool = typer.Option(
        False, help="Fill hashes that were never recorded (never overwrites a mismatch)."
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
