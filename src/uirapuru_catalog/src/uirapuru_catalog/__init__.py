"""src/uirapuru_catalog/src/uirapuru_catalog/__init__.py

Uirapuru telescope catalog: inventory, executions, products and provenance.

Layering (hexagonal, as in the rest of the ecosystem):

- ``domain/`` — enums and immutable value objects; imports nothing from the
  other layers.
- ``ports/`` — the interfaces the application depends on (``typing.Protocol``).
- ``adapters/sql/`` — SQLModel tables and the SQL implementation (PostgreSQL in
  production, SQLite for development/tests).
- ``application/`` — use cases (`verify`).
- ``cli/`` — the ``uirapuru-catalog`` entry point.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

__version__ = "0.1.0"
