"""src/uirapuru_telescope/tests/record/test_calibration_sink.py

One session, one SDHDF file: the ``sky`` pass fills ``astronomy_data`` and a
``hot`` pass appends ``calibrator_data`` to the *same* file, flipping
``CALIBRATION_MODE`` and recording the load in the history.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import h5py
import numpy as np
import pytest
from bingo_sdhdf import factory as sdhdf_factory
from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.domain.enums import PassKind, RunStatus

from uirapuru_record.adapters.catalog_registry import CatalogRunRegistrar
from uirapuru_record.adapters.sdhdf_writer import SdhdfRecordSink

_SPECTRA = 4
_NCHANNELS = 16


def _metadata_file(
    tmp_path: Path, *, name: str = "observation_metadata.json", utc_start: str = "None"
) -> Path:
    metadata = {
        "project": {"REAL_USER": "operator", "PROJECT_NAME": "Uirapuru First Light"},
        "observation": {
            "OBSERVER": "operator",
            "OBSERVATION_TYPE": "SCAN",
            "UTC_START": utc_start,
        },
        "instrument": {
            "NAME": "backend-01",
            "MODEL": "Skarab",
            "BITSTREAM_NAME": "b.fpg",
        },
        "receiver": {"RECEIVER_NAME": "UIRAPURU_REC_01", "DIAGRAM_FILE": "None"},
        "telescope": {"TELESCOPE_TYPE": "transit"},
        "beam": {"LABEL": "beam_0", "ALT": 0.0, "AZ": 0.0},
        "band": {"LABEL": "band_0", "NUMBER_OF_CHANNELS": _NCHANNELS},
    }
    path = tmp_path / name
    path.write_text(json.dumps(metadata))
    return path


def _record(sink: SdhdfRecordSink) -> None:
    for index in range(_SPECTRA):
        spectrum = np.linspace(0.0, 1.0, _NCHANNELS, dtype="<f4") + index
        sink.add_frame(index, 1000.0 + index, spectrum)
    sink.close()


def _read_flag(path: Path) -> bytes:
    with h5py.File(path, "r") as handle:
        # fixed-width |S4 field: strip the padding
        return bytes(handle["metadata/primary_header"]["CALIBRATION_MODE"][()]).rstrip(b"\x00")


def test_sky_then_calibration_share_one_session_file(tmp_path: Path) -> None:
    metadata = _metadata_file(tmp_path)
    output = tmp_path / "session.hdf"

    sky = SdhdfRecordSink(output, metadata, nchannels=_NCHANNELS, calibration_mode="sky")
    _record(sky)
    assert _read_flag(output) == b"OFF"
    with h5py.File(output, "r") as handle:
        assert handle["beam_0/band_0/astronomy_data/data"].shape[0] == _SPECTRA
        assert handle["beam_0/band_0/calibrator_data/data"].shape[0] != _SPECTRA

    hot = SdhdfRecordSink(output, metadata, nchannels=_NCHANNELS, calibration_mode="hot")
    _record(hot)

    with h5py.File(output, "r") as handle:
        assert handle["beam_0/band_0/astronomy_data/data"].shape[0] == _SPECTRA
        assert handle["beam_0/band_0/calibrator_data/data"].shape[0] == _SPECTRA
    assert _read_flag(output) == b"ON"

    report = sdhdf_factory.validate_sdhdf(output, version="bingo-1.0")
    assert report.ok, report.errors

    loads = [
        entry.description
        for entry in sdhdf_factory.query_history(output)
        if "calibration load" in str(entry.description)
    ]
    assert loads == [f"chunk 1: {_SPECTRA} frames flushed (calibration load: HOT)"]


@pytest.mark.parametrize("mode", ["warm", "cold"])
def test_every_calibration_load_flips_the_flag(tmp_path: Path, mode: str) -> None:
    metadata = _metadata_file(tmp_path)
    output = tmp_path / f"{mode}.hdf"
    sink = SdhdfRecordSink(output, metadata, nchannels=_NCHANNELS, calibration_mode=mode)
    _record(sink)

    with h5py.File(output, "r") as handle:
        assert handle["beam_0/band_0/calibrator_data/data"].shape[0] == _SPECTRA
    assert _read_flag(output) == b"ON"


def test_calibration_pass_registers_on_the_sky_session(
    tmp_path: Path, catalog_url: str, registrar: CatalogRunRegistrar
) -> None:
    """One session == one catalog run: the hot pass must not be refused.

    The catalog refuses to touch a closed run without an explicit force; a
    calibration pass appends to the session file, so it re-opens the run and
    re-closes it with the new content hash — while the run keeps the session
    start recorded by the sky pass, not the start of the calibration excursion.
    """
    sky = _metadata_file(tmp_path, name="sky.json", utc_start="2026-09-20T10:00:00")
    hot = _metadata_file(tmp_path, name="hot.json", utc_start="2026-09-20T11:00:00")
    output = tmp_path / "session.hdf"

    _record(
        SdhdfRecordSink(
            output,
            sky,
            nchannels=_NCHANNELS,
            calibration_mode="sky",
            registrar=registrar,
        )
    )
    _record(
        SdhdfRecordSink(
            output,
            hot,
            nchannels=_NCHANNELS,
            calibration_mode="hot",
            registrar=registrar,
        )
    )

    catalog = SqlCatalog(catalog_url)
    run = catalog.get_run(name="session")
    assert run.utc_start == datetime(2026, 9, 20, 10, 0)
    assert run.calibration_mode == "hot"
    passes = catalog.list_passes(run_name="session")
    assert [(item.ordinal, item.kind) for item in passes] == [
        (1, PassKind.SKY),
        (2, PassKind.HOT),
    ]
    # the file changed when the calibrator data was appended: the merged product
    # carries the hash of the file as it is now, which is what ``verify`` checks
    assert run.sdhdf_sha256 == sha256_file(output)


def test_leave_open_records_the_file_and_keeps_the_run_running(
    tmp_path: Path, catalog_url: str, registrar: CatalogRunRegistrar
) -> None:
    """A part of an observation stops without the run claiming an outcome.

    The sky part is recorded -- file, hash, pass -- and the run stays ``running``,
    because the calibration taken after manual work on the receiver is still to
    come. The run points at the file as it is now, which is what ``verify``
    checks, and the next part appends to it without forcing anything.
    """
    sky = _metadata_file(tmp_path, name="sky.json", utc_start="2026-09-20T10:00:00")
    hot = _metadata_file(tmp_path, name="hot.json", utc_start="2026-09-20T11:00:00")
    output = tmp_path / "session.hdf"

    _record(
        SdhdfRecordSink(
            output,
            sky,
            nchannels=_NCHANNELS,
            calibration_mode="sky",
            registrar=registrar,
            leave_open=True,
        )
    )

    catalog = SqlCatalog(catalog_url)
    run = catalog.get_run(name="session")

    assert run.status is RunStatus.RUNNING
    assert run.utc_end is None
    assert run.sdhdf_sha256 == sha256_file(output)
    assert [item.kind for item in catalog.list_passes(run_name="session")] == [PassKind.SKY]

    # the last part of the same observation appends its pass and closes the run
    _record(
        SdhdfRecordSink(
            output,
            hot,
            nchannels=_NCHANNELS,
            calibration_mode="hot",
            registrar=registrar,
        )
    )

    closed = catalog.get_run(name="session")
    assert closed.status is RunStatus.COMPLETED
    assert closed.utc_end is not None
    assert [(item.ordinal, item.kind) for item in catalog.list_passes(run_name="session")] == [
        (1, PassKind.SKY),
        (2, PassKind.HOT),
    ]
