"""src/uirapuru_catalog/tests/conftest.py

Fixtures of the catalog test suite: a throw-away SQLite catalog, an installed
site/facility, and helpers to build files with a known content hash.

SQLite is used on purpose: it is the backend where the defects hide (it does not
enforce foreign keys unless asked, it has no ``TIMESTAMP WITH TIME ZONE``), so a
suite that passes here and against PostgreSQL in CI covers both realities.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.domain.enums import RunStatus
from uirapuru_catalog.domain.models import RunDraft


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    """URL of an empty SQLite database inside the test's ``tmp_path``."""
    return f"sqlite:///{tmp_path / 'catalog.db'}"


@pytest.fixture
def catalog(db_url: str) -> SqlCatalog:
    """A catalog with the schema (tables + views) already created."""
    instance = SqlCatalog(db_url)
    instance.initialize()
    return instance


@pytest.fixture
def facility_id(catalog: SqlCatalog) -> int:
    """Id of an installed facility ('Uirapuru') ready to receive runs."""
    site = catalog.ensure_site(
        name="Uirapuru",
        latitude_deg=-7.2719,
        longitude_deg=-36.8383,
        elevation_m=550.0,
        timezone="America/Fortaleza",
    )
    return catalog.ensure_facility(site_id=site.id, name="Uirapuru").id


@pytest.fixture
def open_run(catalog: SqlCatalog, facility_id: int) -> Callable[..., int]:
    """Open a run and return its id (name defaults to ``first_light``)."""

    def _open(name: str = "first_light", **overrides: object) -> int:
        values: dict[str, object] = {
            "name": name,
            "facility_id": facility_id,
            "utc_start": datetime(2026, 9, 20, 10, 0, tzinfo=UTC),
            "status": RunStatus.RUNNING,
        }
        values.update(overrides)
        draft = RunDraft(**values)  # type: ignore[arg-type]
        return catalog.open_run(draft).id

    return _open


@pytest.fixture
def make_file(tmp_path: Path) -> Callable[[str, bytes], tuple[Path, str]]:
    """Write a file and return ``(path, sha256)`` — the catalog's anchor."""

    def _make(name: str, content: bytes = b"payload") -> tuple[Path, str]:
        path = tmp_path / name
        path.write_bytes(content)
        assert sha256_file(path) == sha256_file(path)
        return path, sha256_file(path)

    return _make
