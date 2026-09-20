"""src/uirapuru_catalog/src/uirapuru_catalog/adapters/sql/views.py

The ``obscore`` view: the catalog exposed in the IVOA ObsCore vocabulary.

Why a view instead of more columns: ``obs_id`` *is* the run name,
``t_min``/``t_max`` *are* ``utc_start``/``utc_end``. Storing them twice would
create two truths that can drift; projecting them keeps the ObsCore contract
(decision 4 of ADR-0011) without duplicating a single fact.

The view is created by the Alembic baseline and by ``schema.initialize_schema``,
so a SQLite test database and a production PostgreSQL database expose exactly
the same interface.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from sqlalchemy import Engine, text

#: Name of the ObsCore view (the standard name, kept unqualified).
OBCORE_VIEW = "obscore"

#: Columns of ``obscore``, in the order the view projects them.
OBCORE_COLUMNS: tuple[str, ...] = (
    "obs_id",
    "obs_collection",
    "obs_publisher_did",
    "facility_name",
    "instrument_name",
    "target_name",
    "s_ra",
    "s_dec",
    "s_fov",
    "s_resolution",
    "t_min",
    "t_max",
    "t_exptime",
    "em_min",
    "em_max",
    "pol_states",
    "calib_level",
    "access_url",
    "access_format",
    "access_estsize",
)

#: DDL of the view. ``||`` (string concatenation) is understood by both
#: PostgreSQL and SQLite, so no dialect branching is needed.
_OBCORE_SQL = f"""
CREATE VIEW {OBCORE_VIEW} AS
SELECT
    r.name                            AS obs_id,
    r.obs_collection                  AS obs_collection,
    'ivo://uirapuru/catalog#' || r.name AS obs_publisher_did,
    COALESCE(r.facility_name, f.name) AS facility_name,
    r.instrument_name                 AS instrument_name,
    r.target_name                     AS target_name,
    r.s_ra                            AS s_ra,
    r.s_dec                           AS s_dec,
    r.s_fov                           AS s_fov,
    r.s_resolution                    AS s_resolution,
    r.utc_start                       AS t_min,
    r.utc_end                         AS t_max,
    r.t_exptime                       AS t_exptime,
    r.em_min                          AS em_min,
    r.em_max                          AS em_max,
    r.pol_states                      AS pol_states,
    r.calib_level                     AS calib_level,
    r.access_url                      AS access_url,
    r.access_format                   AS access_format,
    r.access_estsize                  AS access_estsize
FROM session_run AS r
LEFT JOIN facility AS f ON f.facility_id = r.facility_id
"""


def create_views(engine: Engine) -> None:
    """(Re)create the catalog views on ``engine``."""
    with engine.begin() as connection:
        connection.execute(text(f"DROP VIEW IF EXISTS {OBCORE_VIEW}"))
        connection.execute(text(_OBCORE_SQL))


def drop_views(engine: Engine) -> None:
    """Drop the catalog views (used by tests and by a future re-provisioning)."""
    with engine.begin() as connection:
        connection.execute(text(f"DROP VIEW IF EXISTS {OBCORE_VIEW}"))
