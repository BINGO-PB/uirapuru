"""src/uirapuru_catalog/src/uirapuru_catalog/config.py

Where the catalog is told which database to use.

Precedence, from the most explicit to the most convenient:

1. the ``--db-url`` command line option;
2. ``UIRAPURU_CATALOG_DB_URL``;
3. ``BINGO_SDHDF_FILES_DB_URL`` — the variable the recorder used before the
   catalog moved here; honoured with a deprecation warning so an existing
   deployment keeps working while it is migrated;
4. a local ``catalog.db`` SQLite file, which makes ``uirapuru-catalog`` usable
   out of the box (development, a quick inspection, a field laptop).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
from pathlib import Path

#: Canonical environment variable of this project.
DB_URL_ENV = "UIRAPURU_CATALOG_DB_URL"

#: Environment variable of the previous implementation (kept for the migration).
LEGACY_DB_URL_ENV = "BINGO_SDHDF_FILES_DB_URL"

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
    legacy = os.getenv(LEGACY_DB_URL_ENV)
    if legacy:
        return legacy
    return default_db_url()


def database_origin(explicit: str | None = None) -> str:
    """Describe *where* the URL came from (for logs and ``db status``)."""
    if explicit:
        return "--db-url"
    if os.getenv(DB_URL_ENV):
        return DB_URL_ENV
    if os.getenv(LEGACY_DB_URL_ENV):
        return f"{LEGACY_DB_URL_ENV} (deprecated)"
    return f"default ({DEFAULT_SQLITE_PATH})"
