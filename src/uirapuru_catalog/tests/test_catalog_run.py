"""src/uirapuru_catalog/tests/test_catalog_run.py

The lifecycle of a session run: opening, annotating with passes, closing with
products, and the policy that a closed run is delivered data.

These tests are the executable form of the two promises that make the catalog
useful: nothing recorded is ever lost, and a closed run is never modified by
accident.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.adapters.sql.models import ProductLineage
from uirapuru_catalog.domain.enums import (
    CalibrationLevel,
    IoDirection,
    LineageRelation,
    MembershipRole,
    PassKind,
    ProductKind,
    Role,
    RunStatus,
    SourceKind,
    StreamTransport,
)
from uirapuru_catalog.domain.models import (
    IoDraft,
    LineageDraft,
    MembershipDraft,
    ObsCoreFields,
    PassDraft,
    PipelineRunDraft,
    ProductDraft,
    RunDraft,
)
from uirapuru_catalog.ports.catalog import RunAlreadyClosedError, UnknownRunError

OPEN = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
CLOSE = datetime(2026, 9, 20, 10, 1, tzinfo=UTC)


def _sdhdf_draft(path: Path, digest: str, **overrides: object) -> ProductDraft:
    return ProductDraft(
        kind=ProductKind.SDHDF,
        name=path.name,
        path=str(path),
        sha256=digest,
        size_bytes=path.stat().st_size,
        host="bingo-02",
        sdhdf_class="astronomy_data",
        **overrides,  # type: ignore[arg-type]
    )


def test_inventory_identity_and_membership(catalog: SqlCatalog, facility_id: int) -> None:
    project = catalog.ensure_project(code="BS-001", name="BINGO Survey")
    person = catalog.ensure_person(full_name="Luciano Barosi", email="lbarosi@example.org")
    account = catalog.ensure_account(
        person_id=person.id, username="barosi", role=Role.ADMIN, os_user="lbarosi"
    )
    catalog.ensure_membership(
        MembershipDraft(project_id=project.id, person_id=person.id, role=MembershipRole.PI)
    )
    site = catalog.ensure_site(
        name="Uirapuru",
        latitude_deg=-7.2719,
        longitude_deg=-36.8383,
        elevation_m=550.0,
        timezone="America/Fortaleza",
    )

    assert account.role is Role.ADMIN
    assert account.os_user == "lbarosi"
    assert facility_id > 0
    assert site.latitude_deg == pytest.approx(-7.2719)
    # "ensure" is idempotent: the natural keys are the identity.
    assert (
        catalog.ensure_person(full_name="Outro Nome", email="lbarosi@example.org").id == person.id
    )
    assert catalog.ensure_project(code="BS-001", name="Outro nome").id == project.id


def test_open_run_and_passes(catalog: SqlCatalog, open_run: Callable[..., int]) -> None:
    run_id = open_run("first_light")

    catalog.add_pass(
        run_name="first_light",
        draft=PassDraft(
            ordinal=1,
            name="sky",
            kind=PassKind.SKY,
            duration_s=12.0,
            source=SourceKind.SPEAD,
            stream_transport=StreamTransport.UDP,
            n_fft=4096,
            n_channels=1024,
        ),
    )
    catalog.add_pass(
        run_name="first_light",
        draft=PassDraft(ordinal=2, name="hot", kind=PassKind.HOT, calibration_mode="ON"),
    )

    run = catalog.get_run(name="first_light")
    passes = catalog.list_passes(run_name="first_light")

    assert run_id > 0
    assert run.status is RunStatus.RUNNING
    assert run.n_passes == 2
    assert [item.kind for item in passes] == [PassKind.SKY, PassKind.HOT]
    assert passes[0].ordinal == 1


def test_close_registers_products_and_fills_the_cache(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run("first_light")
    path, digest = make_file("first_light.hdf", b"sdhdf-bytes")

    run = catalog.close_run(
        name="first_light",
        utc_end=CLOSE,
        products=[_sdhdf_draft(path, digest)],
        calibration_mode="ON",
    )
    products = catalog.list_products(run_name="first_light")

    assert run.status is RunStatus.COMPLETED
    assert run.calibration_mode == "ON"
    assert run.t_exptime == 60.0
    assert run.sdhdf_path == str(path)
    assert run.sdhdf_sha256 == digest
    assert run.sdhdf_size_bytes == len(b"sdhdf-bytes")
    assert len(products) == 1
    assert products[0].kind is ProductKind.SDHDF
    assert products[0].run_name == "first_light"
    assert products[0].sdhdf_class == "astronomy_data"


def test_leave_open_registers_the_file_and_keeps_the_run_running(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    """One part of an observation stops without the run claiming an outcome.

    The file and its hash are evidence the moment they exist, so they are
    recorded; the *outcome* is not, because another part is still to come (a
    calibration taken after manual work on the receiver). The run left open is
    also what tells the next session that this file is resumed, not overwritten
    -- and what lets it append a pass without forcing anything.
    """
    open_run("first_light")
    path, digest = make_file("first_light.hdf", b"sky-part")

    run = catalog.close_run(
        name="first_light",
        utc_end=CLOSE,
        products=[_sdhdf_draft(path, digest)],
        leave_open=True,
    )

    assert run.status is RunStatus.RUNNING
    assert run.utc_end is None
    assert run.t_exptime is None
    assert run.sdhdf_sha256 == digest
    assert len(catalog.list_products(run_name="first_light")) == 1

    # the next part appends its pass without having to force anything
    catalog.add_pass(
        run_name="first_light",
        draft=PassDraft(ordinal=1, name="hot", kind=PassKind.HOT, calibration_mode="ON"),
    )
    assert [item.kind for item in catalog.list_passes(run_name="first_light")] == [PassKind.HOT]

    # and the session that finishes the observation closes it for real
    closed = catalog.close_run(
        name="first_light",
        utc_end=datetime(2026, 9, 20, 11, 0, tzinfo=UTC),
        products=[],
    )

    assert closed.status is RunStatus.COMPLETED
    assert closed.utc_end is not None


def test_closed_run_is_delivered_data(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    facility_id: int,
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run("first_light")
    path, digest = make_file("first_light.hdf", b"revision-one")
    catalog.close_run(name="first_light", utc_end=CLOSE, products=[_sdhdf_draft(path, digest)])

    with pytest.raises(RunAlreadyClosedError):
        catalog.close_run(name="first_light", utc_end=CLOSE, products=[])
    with pytest.raises(RunAlreadyClosedError):
        catalog.add_pass(
            run_name="first_light",
            draft=PassDraft(ordinal=3, name="cold", kind=PassKind.COLD),
        )
    with pytest.raises(RunAlreadyClosedError):
        catalog.open_run(RunDraft(name="first_light", facility_id=facility_id))

    # Re-registering is explicit, and it *merges*: the same path means the same
    # product (new revision), so the row is updated instead of duplicated.
    _, second = make_file("first_light.hdf", b"revision-two")
    run = catalog.close_run(
        name="first_light",
        utc_end=datetime(2026, 9, 20, 11, 0, tzinfo=UTC),
        products=[_sdhdf_draft(path, second)],
        force=True,
    )
    products = catalog.list_products(run_name="first_light")

    assert run.sdhdf_sha256 == second
    assert len(products) == 1
    assert products[0].sha256 == second


def test_products_merge_by_run_kind_path(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run("first_light")
    sdhdf_path, sdhdf_digest = make_file("first_light.hdf", b"data")
    bitstream_path, bitstream_digest = make_file("uirapuru.fpg", b"bitstream")

    catalog.close_run(
        name="first_light",
        utc_end=CLOSE,
        products=[
            _sdhdf_draft(sdhdf_path, sdhdf_digest),
            ProductDraft(
                kind=ProductKind.BITSTREAM,
                name=bitstream_path.name,
                path=str(bitstream_path),
                sha256=bitstream_digest,
                size_bytes=bitstream_path.stat().st_size,
            ),
        ],
    )
    catalog.register_product(
        run_name="first_light",
        draft=ProductDraft(
            kind=ProductKind.BITSTREAM,
            name=bitstream_path.name,
            path=str(bitstream_path),
            sha256=bitstream_digest,
            size_bytes=bitstream_path.stat().st_size,
        ),
    )

    products = catalog.list_products(run_name="first_light")

    assert {product.kind for product in products} == {
        ProductKind.SDHDF,
        ProductKind.BITSTREAM,
    }
    assert len(products) == 2
    # A location row was recorded for the hosted product.
    with catalog.engine.connect() as connection:
        locations = connection.execute(text("SELECT COUNT(*) FROM product_location")).scalar_one()
    assert locations == 1


def test_lineage_and_pipeline_run(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run("first_light")
    sdhdf_path, sdhdf_digest = make_file("first_light.hdf", b"raw")
    netcdf_path, netcdf_digest = make_file("first_light.nc", b"exported")

    run = catalog.close_run(
        name="first_light",
        utc_end=CLOSE,
        products=[_sdhdf_draft(sdhdf_path, sdhdf_digest)],
    )
    raw = catalog.list_products(run_name="first_light")[0]
    exported = catalog.register_product(
        run_name="first_light",
        draft=ProductDraft(
            kind=ProductKind.NETCDF,
            name=netcdf_path.name,
            path=str(netcdf_path),
            sha256=netcdf_digest,
            size_bytes=netcdf_path.stat().st_size,
            calib_level=CalibrationLevel.CALIBRATED,
        ),
    )
    procedure = catalog.ensure_procedure(name="export-netcdf", version="0.1.0", kind="export")
    activity = catalog.register_pipeline_run(
        PipelineRunDraft(procedure_id=procedure.id, run_id=run.id, host="bingo-01"),
        io=[IoDraft(product_id=raw.id, direction=IoDirection.INPUT)],
    )
    catalog.add_lineage(
        LineageDraft(
            parent_product_id=raw.id,
            child_product_id=exported.id,
            relation=LineageRelation.DERIVED_FROM,
            pipeline_run_id=activity.id,
        )
    )

    assert exported.calib_level is CalibrationLevel.CALIBRATED
    assert activity.procedure_id == procedure.id
    with Session(catalog.engine) as session:
        rows = session.exec(select(ProductLineage)).all()
    assert len(rows) == 1
    assert rows[0].pipeline_run_id == activity.id


def test_unknown_run_is_reported(catalog: SqlCatalog) -> None:
    with pytest.raises(UnknownRunError):
        catalog.get_run(name="does-not-exist")


def test_runs_are_listed_newest_first(
    catalog: SqlCatalog, open_run: Callable[..., int], facility_id: int
) -> None:
    open_run("older", utc_start=datetime(2026, 9, 19, 21, 0, tzinfo=UTC))
    open_run("newer", utc_start=datetime(2026, 9, 20, 21, 0, tzinfo=UTC))
    catalog.open_run(RunDraft(name="undated", facility_id=facility_id))

    names = [run.name for run in catalog.list_runs()]

    assert names == ["newer", "older", "undated"]

    only_running = catalog.list_runs(status=RunStatus.RUNNING)

    assert [run.name for run in only_running] == ["newer", "older"]
    assert [run.name for run in catalog.list_runs(status=RunStatus.PLANNED)] == ["undated"]


def test_calibration_append_reopens_a_closed_session_with_force(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    facility_id: int,
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    """One session == one SDHDF file: a calibrator pass appends to it.

    The sky pass creates and closes the file; the hot pass then writes its
    calibrator data into the *same* file, so both the run metadata and the
    recorded hash change. The catalog accepts that only with an explicit
    ``force`` (a closed run is delivered data), the pass list only grows, and
    the re-close re-records the hash — which is what makes the change visible to
    ``verify`` instead of leaving a stale product behind.
    """
    open_run("session")
    path, sky_digest = make_file("session.hdf", b"sky")
    catalog.add_pass(run_name="session", draft=PassDraft(ordinal=1, name="sky", kind=PassKind.SKY))
    catalog.close_run(name="session", utc_end=CLOSE, products=[_sdhdf_draft(path, sky_digest)])

    catalog.open_run(
        RunDraft(name="session", facility_id=facility_id, calibration_mode="hot"),
        force=True,
    )
    appended = catalog.add_pass(
        run_name="session",
        draft=PassDraft(ordinal=2, name="hot", kind=PassKind.HOT),
        force=True,
    )
    _, session_digest = make_file("session.hdf", b"sky+hot")
    run = catalog.close_run(
        name="session",
        utc_end=datetime(2026, 9, 20, 10, 30, tzinfo=UTC),
        products=[_sdhdf_draft(path, session_digest)],
        calibration_mode="hot",
        force=True,
    )

    assert appended.ordinal == 2
    assert [item.ordinal for item in catalog.list_passes(run_name="session")] == [1, 2]
    assert run.calibration_mode == "hot"
    assert run.sdhdf_sha256 == session_digest
    assert len(catalog.list_products(run_name="session")) == 1


def test_obscore_view_projects_the_run(catalog: SqlCatalog, open_run: Callable[..., int]) -> None:
    open_run(
        "first_light",
        obscore=ObsCoreFields(
            obs_collection="Uirapuru First Light",
            target_name="HI drift scan",
            s_ra=240.0,
            s_dec=25.0,
            em_min=0.238,
            em_max=0.306,
            pol_states="XRYR",
            instrument_name="uirapuru_decimation8_1k",
            access_format="application/x-hdf5",
            access_estsize=1024,
            calib_level=CalibrationLevel.RAW,
        ),
    )

    with catalog.engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT obs_id, facility_name, obs_publisher_did, t_min, em_min, pol_states "
                "FROM obscore"
            )
        ).one()

    assert row.obs_id == "first_light"
    assert row.facility_name == "Uirapuru"
    assert row.obs_publisher_did == "ivo://uirapuru/catalog#first_light"
    assert row.t_min is not None
    assert row.em_min == pytest.approx(0.238)
    assert row.pol_states == "XRYR"
