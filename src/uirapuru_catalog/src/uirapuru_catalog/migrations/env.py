"""src/uirapuru_catalog/src/uirapuru_catalog/migrations/env.py

Alembic environment of the catalog.

There is no ``alembic.ini``: the configuration is built programmatically by
:func:`uirapuru_catalog.adapters.sql.schema.alembic_config`, so ``catalog db
upgrade`` works from an installed wheel and the connection string never has to
be duplicated in a file. ``alembic`` itself still works when invoked by hand
through that same config (``-c`` would expect an INI file, which this project
deliberately does not have):

    uv run python -c "from alembic import command; from
    uirapuru_catalog.adapters.sql.schema import alembic_config;
    command.revision(alembic_config('sqlite:///dev.db'), autogenerate=True,
    message='next')"

``render_as_batch`` is enabled on SQLite because it cannot ``ALTER`` a column in
place — batch mode rewrites the table instead, which keeps the development
backend able to follow the same migrations as PostgreSQL.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

import uirapuru_catalog.adapters.sql.models  # noqa: F401  (registers the tables)
from uirapuru_catalog.config import resolve_db_url

config = context.config
target_metadata = SQLModel.metadata


def _database_url() -> str:
    """Connection string: the caller's, else the project configuration."""
    configured = config.get_main_option("sqlalchemy.url")
    return configured or resolve_db_url()


def run_migrations_offline() -> None:
    """Emit the migrations as SQL, without connecting to a database."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run the migrations against a live database."""
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=connection.dialect.name == "sqlite",
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
