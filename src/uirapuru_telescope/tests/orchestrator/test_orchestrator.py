"""src/uirapuru_telescope/tests/orchestrator/test_orchestrator.py

End-to-end: the orchestrator starts ``uirapuru_record`` + ``uirapuru_acquire
--simulate`` as subprocesses; the recorder produces a valid SDHDF file and
registers it in the catalog.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

from bingo_sdhdf import factory as sdhdf_factory
from uirapuru_catalog.adapters.sql.catalog import SqlCatalog

ORCHESTRATOR_MODULE = "uirapuru_orchestrator.uirapuru_orchestrator"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _metadata_file(tmp_path: Path) -> Path:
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
        "band": {"LABEL": "band_0", "NUMBER_OF_CHANNELS": 1500},
    }
    path = tmp_path / "observation_metadata.json"
    path.write_text(json.dumps(metadata))
    return path


def test_orchestrator_end_to_end(tmp_path: Path) -> None:
    metadata = _metadata_file(tmp_path)
    output = tmp_path / "obs.hdf"
    db_url = f"sqlite:///{tmp_path / 'catalog.db'}"
    port = _free_port()

    cmd = [
        sys.executable,
        "-m",
        ORCHESTRATOR_MODULE,
        "--output",
        str(output),
        "--metadata",
        str(metadata),
        "--db-url",
        db_url,
        "--duration",
        "2",
        "--simulate",
        "--bind-port",
        str(port),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
    assert result.returncode == 0, result.stdout + result.stderr
    assert output.is_file()

    report = sdhdf_factory.validate_sdhdf(output, version="bingo-1.0")
    assert report.ok, report.errors

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape[0] >= 1  # at least one integration was recorded

    catalog = SqlCatalog(db_url)
    assert [run.name for run in catalog.list_runs()] == ["obs"]
    assert catalog.get_run(name="obs").utc_end is not None
