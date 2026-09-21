"""src/uirapuru_telescope/tests/record/conftest.py

Fixtures for the recording client tests.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from uirapuru_catalog.adapters.sql.catalog import SqlCatalog

from uirapuru_record.adapters.catalog_registry import (
    CatalogRunRegistrar,
    CatalogSettings,
)


def write_metadata(path: Path) -> Path:
    """Write a valid Uirapuru-style observation-metadata template."""
    metadata = {
        "project": {"REAL_USER": "operator", "PROJECT_NAME": "Uirapuru First Light"},
        "observation": {
            "OBSERVER": "operator",
            "OBSERVATION_TYPE": "DRIFT-SCAN",
            "UTC_START": "None",
        },
        "instrument": {
            "NAME": "backend-01",
            "MODEL": "Skarab",
            "BITSTREAM_NAME": "b.fpg",
        },
        "receiver": {"RECEIVER_NAME": "UIRAPURU_REC_01", "DIAGRAM_FILE": "d.png"},
        "telescope": {"TELESCOPE_TYPE": "transit"},
        "beam": {"LABEL": "beam_0", "ALT": 0.0, "AZ": 0.0},
        # the decimation-8 design's grid: 1024 channels of 375 MHz centred on
        # 1120 MHz. ``CHANNEL_WIDTH`` is declared in kHz by the schema.
        # dimension 1 of ``data`` is the schema's PRODUCT_TYPE axis: this design
        # records the four products of the payload item 0x1800
        "band": {
            "LABEL": "band",
            "CENTRE_FREQUENCY": 1120.0,
            "LOW_FREQUENCY": 932.5,
            "HIGH_FREQUENCY": 1307.5,
            "NUMBER_OF_CHANNELS": 1024,
            "NUMBER_OF_POLARISATIONS": 4,
            "CHANNEL_WIDTH": 366.2109375,
        },
    }
    path.write_text(json.dumps(metadata))
    return path


@pytest.fixture
def metadata_file(tmp_path: Path) -> Path:
    return write_metadata(tmp_path / "observation_metadata.json")


@pytest.fixture
def catalog_url(tmp_path: Path) -> str:
    """URL of a throw-away catalog database for the test."""
    return f"sqlite:///{tmp_path / 'catalog.db'}"


@pytest.fixture
def registrar(catalog_url: str) -> CatalogRunRegistrar:
    """The catalog registrar the sink writes through (schema created)."""
    return CatalogRunRegistrar.from_settings(CatalogSettings(db_url=catalog_url))


@pytest.fixture
def catalog(catalog_url: str) -> SqlCatalog:
    """Read side of the same catalog, so a test can assert what was recorded."""
    instance = SqlCatalog(catalog_url)
    instance.initialize()
    return instance
