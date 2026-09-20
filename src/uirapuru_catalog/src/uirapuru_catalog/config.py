"""src/uirapuru_catalog/src/uirapuru_catalog/config.py

Where the catalog is told which database to use.

Precedence, from the most explicit to the most convenient:

1. the ``--db-url`` command line option;
2. ``UIRAPURU_CATALOG_DB_URL``;
3. a local ``catalog.db`` SQLite file, which makes ``uirapuru-catalog`` usable
   out of the box (development, a quick inspection, a field laptop).

There is deliberately no fallback to a previous variable name: this catalog
starts with an empty database (ADR-0011 §13), so there is no deployment whose
configuration has to keep working.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
from pathlib import Path

#: Canonical environment variable of this project.
DB_URL_ENV = "UIRAPURU_CATALOG_DB_URL"

#: Environment variable holding the DSN used by the PostgreSQL test suite.
TEST_DB_URL_ENV = "UIRAPURU_TEST_POSTGRES_URL"

#: Default file used when nothing else is configured.
DEFAULT_SQLITE_PATH = Path("catalog.db")


def default_db_url() -> str:
    """Return the SQLite URL of the default local catalog file."""
    return f"sqlite:///{DEFAULT_SQLITE_PATH}"


def resolve_db_url(explicit: str | None = None) -> str:
    """Resolve the database URL following the documented precedence."""
    if explicit:
        return explicit
    url = os.getenv(DB_URL_ENV)
    if url:
        return url
    return default_db_url()


def database_origin(explicit: str | None = None) -> str:
    """Describe *where* the URL came from (for logs and ``db status``)."""
    if explicit:
        return "--db-url"
    if os.getenv(DB_URL_ENV):
        return DB_URL_ENV
    return f"default ({DEFAULT_SQLITE_PATH})"
