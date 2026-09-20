"""src/uirapuru_catalog/src/uirapuru_catalog/adapters/sql/schema.py

Schema lifecycle of the catalog: provision, inspect and upgrade.

Three deliberate choices, all of them responses to defects of the previous
catalog:

1. **``status`` inspects columns, not only tables.** ``create_all`` never alters
   an existing table, so a database can be "complete" by table name and still be
   missing a column or a unique constraint (the ``users.name`` case). Comparing
   the columns is what turns a silent drift into a reported one.
2. **``upgrade`` is Alembic**, not ``create_all``: schema changes are ordered,
   reviewable and reversible.
3. **The views are part of the schema**: ``init`` and the Alembic baseline both
   create them, so a SQLite test database and PostgreSQL expose the same
   interface.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect
from sqlmodel import SQLModel

from uirapuru_catalog.adapters.sql import models
from uirapuru_catalog.adapters.sql.engine import create_catalog_engine
from uirapuru_catalog.adapters.sql.views import OBCORE_VIEW, create_views

#: Directory holding the Alembic environment (inside the package, so the wheel
#: carries it and ``catalog db upgrade`` works from an installed distribution).
MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


@dataclass(frozen=True)
class TableStatus:
    """Presence and size of one table, plus the columns it is missing."""

    name: str
    present: bool
    count: int | None
    missing_columns: tuple[str, ...]


@dataclass(frozen=True)
class SchemaStatus:
    """Result of inspecting a live catalog database."""

    dialect: str
    database: str | None
    connected: bool
    tables: tuple[TableStatus, ...]
    views: tuple[str, ...]

    @property
    def missing_tables(self) -> tuple[str, ...]:
        """Names of the expected tables that do not exist."""
        return tuple(table.name for table in self.tables if not table.present)

    @property
    def missing_columns(self) -> tuple[str, ...]:
        """``table.column`` entries expected but absent (schema drift)."""
        return tuple(
            f"{table.name}.{column}" for table in self.tables for column in table.missing_columns
        )

    @property
    def missing_views(self) -> tuple[str, ...]:
        """Expected views that do not exist."""
        return () if OBCORE_VIEW in self.views else (OBCORE_VIEW,)

    @property
    def counts(self) -> dict[str, int]:
        """Row count per present table."""
        return {table.name: table.count for table in self.tables if table.count is not None}

    @property
    def ready(self) -> bool:
        """True when every expected table, column and view exists."""
        return (
            self.connected
            and not self.missing_tables
            and not self.missing_columns
            and not self.missing_views
        )


def _models_columns() -> dict[str, set[str]]:
    """Expected ``table -> columns`` mapping, from the SQLModel metadata."""
    return {
        name: {column.name for column in table.columns}
        for name, table in SQLModel.metadata.tables.items()
    }


def initialize_schema(database_url: str) -> tuple[str, ...]:
    """Create the catalog tables **and views** on ``database_url`` (idempotent).

    Convenient for development, tests and a fresh deployment. It never alters an
    existing table — use :func:`upgrade_schema` for that.
    """
    engine = create_catalog_engine(database_url)
    try:
        SQLModel.metadata.create_all(engine)
        create_views(engine)
    finally:
        engine.dispose()
    return models.catalog_table_names()


def alembic_config(database_url: str) -> Config:
    """Build the Alembic configuration for ``database_url``.

    The project deliberately has no ``alembic.ini``: the configuration is built
    here so ``catalog db upgrade`` works from an installed wheel and the
    connection string is never duplicated in a file. It is also the handle for
    the manual invocations (``command.upgrade``, ``command.revision
    --autogenerate``, ``command.history``):

        uv run python -c "from alembic import command; from
        uirapuru_catalog.adapters.sql.schema import alembic_config;
        command.revision(alembic_config('sqlite:///dev.db'), autogenerate=True,
        message='next')"
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def upgrade_schema(database_url: str) -> None:
    """Apply the Alembic migrations up to ``head`` on ``database_url``."""
    command.upgrade(alembic_config(database_url), "head")


def _table_status(engine: Engine, expected: dict[str, set[str]]) -> tuple[TableStatus, ...]:
    """Inspect one table of the live database against the expected columns."""
    statuses: list[TableStatus] = []
    with engine.connect() as connection:
        inspector = inspect(connection)
        existing = set(inspector.get_table_names())
        for name, columns in expected.items():
            if name not in existing:
                statuses.append(TableStatus(name, present=False, count=None, missing_columns=()))
                continue
            present = {column["name"] for column in inspector.get_columns(name)}
            count = int(connection.exec_driver_sql(f'SELECT COUNT(*) FROM "{name}"').scalar_one())
            statuses.append(
                TableStatus(
                    name=name,
                    present=True,
                    count=count,
                    missing_columns=tuple(sorted(columns - present)),
                )
            )
    return tuple(statuses)


def schema_status(database_url: str) -> SchemaStatus:
    """Inspect ``database_url``: tables, columns, views and row counts."""
    engine = create_catalog_engine(database_url)
    try:
        expected = _models_columns()
        tables = _table_status(engine, expected)
        with engine.connect() as connection:
            views = tuple(inspect(connection).get_view_names())
        return SchemaStatus(
            dialect=engine.dialect.name,
            database=engine.url.database,
            connected=True,
            tables=tables,
            views=views,
        )
    finally:
        engine.dispose()
