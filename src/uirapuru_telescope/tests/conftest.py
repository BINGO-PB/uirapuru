"""src/uirapuru_telescope/tests/conftest.py

Shared pytest fixtures for the Uirapuru telescope application suite
(acquire / control / record / orchestrator).

The application packages are installed in the workspace environment by ``uv``
(``uv sync`` at the workspace root), so the tests import them directly; only
the real-PostgreSQL helpers live here.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

# Real-PostgreSQL integration tests read their DSN from the catalog's own
# variable; the default run uses SQLite only and skips them.
from uirapuru_catalog.config import TEST_DB_URL_ENV as POSTGRES_ENV

#: Variable the recorder resolves when no ``--db-url`` is given.
CATALOG_ENV = "UIRAPURU_CATALOG_DB_URL"


@pytest.fixture(autouse=True)
def isolated_catalog(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Give every test its own catalog file.

    The recorder registers by default, so a test that spawns one without a URL
    would otherwise drop a ``catalog.db`` in the working tree (and the next test
    would read its rows).
    """
    monkeypatch.setenv(CATALOG_ENV, f"sqlite:///{tmp_path / 'catalog.db'}")


@pytest.fixture(scope="session")
def postgres_url() -> str:
    """DSN of a real PostgreSQL server for integration tests.

    Skips the requesting test when ``BINGO_TEST_POSTGRES_URL`` is unset (the
    default run uses SQLite only). Refuses databases whose name carries no
    ``test`` marker, because :func:`clean_postgres_catalog` drops their tables.
    """
    url = os.getenv(POSTGRES_ENV)
    if not url:
        pytest.skip(f"set {POSTGRES_ENV} to a dedicated '*test*' database to run PostgreSQL tests")
    database = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if "test" not in database:
        pytest.fail(
            f"{POSTGRES_ENV} must target a dedicated '*test*' database (got {database!r}); "
            "refusing to drop tables there"
        )
    return url


@pytest.fixture
def clean_postgres_catalog(postgres_url: str) -> Iterator[str]:
    """A PostgreSQL catalog with an empty schema (tables dropped afterwards).

    The schema is the *catalog's*: the tables come from its SQLModel metadata
    and the ``obscore`` view from its own DDL, so these tests exercise the same
    structure that ``uirapuru-catalog db upgrade`` creates in production.
    """
    # Importing the models registers the tables on ``SQLModel.metadata``.
    from sqlmodel import SQLModel
    from uirapuru_catalog.adapters.sql import models  # noqa: F401
    from uirapuru_catalog.adapters.sql.engine import create_catalog_engine
    from uirapuru_catalog.adapters.sql.views import create_views, drop_views

    engine = create_catalog_engine(postgres_url)
    drop_views(engine)
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    create_views(engine)
    engine.dispose()
    yield postgres_url
    engine = create_catalog_engine(postgres_url)
    drop_views(engine)
    SQLModel.metadata.drop_all(engine)
    engine.dispose()
