"""src/uirapuru_catalog/tests/test_catalog_schema.py

Schema lifecycle: provisioning, drift detection and the SQLite foreign-key
pragma. These are the guards that make ``db status`` trustworthy — a catalog
that *looks* complete while missing a column or an enforced foreign key is worse
than no catalog at all.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.adapters.sql.models import SessionRun, catalog_table_names
from uirapuru_catalog.adapters.sql.schema import initialize_schema, schema_status


def test_initialize_creates_tables_and_view(catalog: SqlCatalog, db_url: str) -> None:
    status = schema_status(db_url)

    assert status.ready
    assert status.missing_tables == ()
    assert status.missing_columns == ()
    assert "obscore" in status.views
    # every table the models declare must exist (no hardcoded count: the schema
    # grows with each phase and the test must grow with it)
    assert len(status.tables) == len(catalog_table_names())


def test_status_reports_missing_columns(db_url: str) -> None:
    """A table that exists with the wrong shape must not be reported as ready."""
    initialize_schema(db_url)
    catalog = SqlCatalog(db_url)
    with catalog.engine.begin() as connection:
        connection.execute(text("DROP TABLE product"))
        connection.execute(text("CREATE TABLE product (product_id INTEGER PRIMARY KEY)"))

    status = schema_status(db_url)

    assert not status.ready
    assert "product.sha256" in status.missing_columns
    assert "product.run_id" in status.missing_columns


def test_status_reports_missing_view(db_url: str) -> None:
    initialize_schema(db_url)
    catalog = SqlCatalog(db_url)
    with catalog.engine.begin() as connection:
        connection.execute(text("DROP VIEW obscore"))

    status = schema_status(db_url)

    assert status.missing_views == ("obscore",)
    assert not status.ready


def test_foreign_keys_are_enforced(db_url: str) -> None:
    """SQLite ignores foreign keys unless the pragma is set per connection."""
    initialize_schema(db_url)
    catalog = SqlCatalog(db_url)

    with Session(catalog.engine) as session:
        session.add(
            SessionRun(
                name="orphan",
                facility_id=9999,
                utc_start=datetime(2026, 9, 20, tzinfo=UTC),
                status="planned",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
