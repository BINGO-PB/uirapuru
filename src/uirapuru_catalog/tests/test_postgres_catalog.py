"""src/uirapuru_catalog/tests/test_postgres_catalog.py

The catalog on the production backend.

SQLite cannot represent everything the catalog relies on, so a green SQLite run
is not proof: ``JSONB`` exists only in PostgreSQL, and only PostgreSQL returns
timezone-aware timestamps (SQLite stores an unqualified string). This test
therefore exercises the same cycle as the SQLite suite — provision, register,
close, verify — and asserts the two things SQLite cannot: the JSON round-trip
through ``JSONB`` and an aware ``utc_end``.

Skipped unless ``UIRAPURU_TEST_POSTGRES_URL`` points at a database whose name
contains ``test`` (the fixture drops its tables).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlmodel import SQLModel

from uirapuru_catalog.adapters.sql import models  # noqa: F401  (registers the tables)
from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.adapters.sql.engine import create_catalog_engine
from uirapuru_catalog.adapters.sql.schema import schema_status
from uirapuru_catalog.adapters.sql.views import create_views, drop_views
from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.verify import verify_products
from uirapuru_catalog.config import TEST_DB_URL_ENV
from uirapuru_catalog.domain.enums import ProductKind, RunStatus
from uirapuru_catalog.domain.models import ProductDraft, RunDraft

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="session")
def postgres_url() -> str:
    """DSN of a dedicated ``*test*`` PostgreSQL database."""
    url = os.getenv(TEST_DB_URL_ENV)
    if not url:
        pytest.skip(f"set {TEST_DB_URL_ENV} to a dedicated '*test*' database to run these tests")
    database = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if "test" not in database:
        pytest.fail(
            f"{TEST_DB_URL_ENV} must target a dedicated '*test*' database (got {database!r}); "
            "refusing to drop tables there"
        )
    return url


@pytest.fixture
def catalog(postgres_url: str) -> Iterator[SqlCatalog]:
    """A PostgreSQL catalog with an empty schema (dropped afterwards)."""
    engine = create_catalog_engine(postgres_url)
    drop_views(engine)
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    create_views(engine)
    engine.dispose()
    yield SqlCatalog(postgres_url)
    engine = create_catalog_engine(postgres_url)
    drop_views(engine)
    SQLModel.metadata.drop_all(engine)
    engine.dispose()


def test_full_cycle_on_postgres(catalog: SqlCatalog, tmp_path: Path) -> None:
    site = catalog.ensure_site(
        name="Uirapuru",
        latitude_deg=-7.2719,
        longitude_deg=-36.8383,
        elevation_m=550.0,
        timezone="America/Fortaleza",
    )
    facility = catalog.ensure_facility(site_id=site.id, name="Uirapuru")
    catalog.open_run(
        RunDraft(
            name="pg_first_light",
            facility_id=facility.id,
            utc_start=datetime(2026, 9, 20, 10, 0, tzinfo=UTC),
            status=RunStatus.RUNNING,
            timebase={"timestamp_scale_hz": 32768, "ref_clock_hz": 175_000_000},
        )
    )
    path = tmp_path / "pg_first_light.hdf"
    path.write_bytes(b"pg-bytes")
    digest = sha256_file(path)

    run = catalog.close_run(
        name="pg_first_light",
        utc_end=datetime(2026, 9, 20, 10, 1, tzinfo=UTC),
        products=[
            ProductDraft(
                kind=ProductKind.SDHDF,
                name=path.name,
                path=str(path),
                sha256=digest,
                size_bytes=path.stat().st_size,
                host="bingo-02",
            )
        ],
    )

    assert run.sdhdf_sha256 == digest
    assert run.t_exptime == 60.0
    # Only PostgreSQL preserves the timezone; SQLite would return a naive value.
    assert run.utc_end is not None
    assert run.utc_end.tzinfo is not None
    assert verify_products(catalog).ok

    status = schema_status(str(catalog.engine.url.render_as_string(hide_password=False)))

    assert status.dialect == "postgresql"
    assert status.ready
    assert status.views == ("obscore",)
