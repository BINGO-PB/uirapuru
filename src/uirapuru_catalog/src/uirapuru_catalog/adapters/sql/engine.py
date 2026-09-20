"""src/uirapuru_catalog/src/uirapuru_catalog/adapters/sql/engine.py

Engine construction: one place that knows the backend quirks.

The only quirk that matters for correctness is SQLite's: it does **not** enforce
foreign keys unless ``PRAGMA foreign_keys=ON`` is set *per connection*. Without
it, development and the whole test suite would happily accept orphan rows and
silently disagree with production PostgreSQL — the classic "works in tests,
fails in production" trap. The listener below removes it.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import sqlite3
from typing import Any

from sqlalchemy import Engine, create_engine, event


def _sqlite_pragma(connection: Any, _record: Any) -> None:
    """Enable foreign-key enforcement on every new SQLite connection."""
    if isinstance(connection, sqlite3.Connection):
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


def create_catalog_engine(database_url: str, *, echo: bool = False) -> Engine:
    """Build the engine for ``database_url`` (PostgreSQL or SQLite).

    The engine is created with ``future=True`` semantics (SQLAlchemy 2.0) and,
    on SQLite, with ``check_same_thread=False`` so the CLI, tests and a
    recording process can share it.
    """
    url = database_url
    connect_args: dict[str, Any] = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    engine = create_engine(url, echo=echo, future=True, connect_args=connect_args)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _sqlite_pragma)
    return engine
