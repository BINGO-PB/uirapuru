"""src/uirapuru_catalog/tests/test_alembic.py

The Alembic baseline must produce the same schema as ``db init`` — otherwise a
fresh deployment and a test database would disagree, and the migrations would
only be exercised in production.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

from uirapuru_catalog.adapters.sql.models import catalog_table_names
from uirapuru_catalog.adapters.sql.schema import schema_status, upgrade_schema


def test_upgrade_creates_tables_and_the_view(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'migrated.db'}"

    upgrade_schema(url)
    status = schema_status(url)

    # the migrations must create exactly what the models declare: comparing with
    # the models (and not with a number) is what keeps this test honest when the
    # model grows — ``ready`` already checks the columns and the view.
    assert status.ready
    assert len(status.tables) == len(catalog_table_names())
    assert status.views == ("obscore",)


def test_upgrade_is_idempotent(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'migrated.db'}"

    upgrade_schema(url)
    upgrade_schema(url)

    assert schema_status(url).ready
