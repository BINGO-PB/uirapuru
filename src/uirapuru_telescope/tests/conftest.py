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

import pytest

# Real-PostgreSQL integration tests read their DSN from this variable; the
# default run uses SQLite only and skips them.
POSTGRES_ENV = "BINGO_TEST_POSTGRES_URL"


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
    """A PostgreSQL catalog with an empty schema (tables dropped afterwards)."""
    # Importing the models registers the tables on ``SQLModel.metadata``.
    from bingo_sdhdf_files.adapters.postgres.models import (
        catalog_table_names,  # noqa: F401
    )
    from sqlmodel import SQLModel, create_engine

    engine = create_engine(postgres_url)
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    engine.dispose()
    yield postgres_url
    engine = create_engine(postgres_url)
    SQLModel.metadata.drop_all(engine)
    engine.dispose()
