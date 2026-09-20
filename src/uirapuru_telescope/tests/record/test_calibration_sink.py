"""src/uirapuru_telescope/tests/record/test_calibration_sink.py

One session, one SDHDF file: the ``sky`` pass fills ``astronomy_data`` and a
``hot`` pass appends ``calibrator_data`` to the *same* file, flipping
``CALIBRATION_MODE`` and recording the load in the history.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
from pathlib import Path

import h5py
import numpy as np
import pytest
from bingo_sdhdf import factory as sdhdf_factory

from uirapuru_record.adapters.sdhdf_writer import SdhdfRecordSink

_SPECTRA = 4
_NCHANNELS = 16


def _metadata_file(tmp_path: Path) -> Path:
    metadata = {
        "project": {"REAL_USER": "operator", "PROJECT_NAME": "Uirapuru First Light"},
        "observation": {"OBSERVER": "operator", "OBSERVATION_TYPE": "SCAN", "UTC_START": "None"},
        "instrument": {"NAME": "backend-01", "MODEL": "Skarab", "BITSTREAM_NAME": "b.fpg"},
        "receiver": {"RECEIVER_NAME": "UIRAPURU_REC_01", "DIAGRAM_FILE": "None"},
        "telescope": {"TELESCOPE_TYPE": "transit"},
        "beam": {"LABEL": "beam_0", "ALT": 0.0, "AZ": 0.0},
        "band": {"LABEL": "band_0", "NUMBER_OF_CHANNELS": _NCHANNELS},
    }
    path = tmp_path / "observation_metadata.json"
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


def test_calibration_pass_registers_on_the_sky_session(tmp_path: Path) -> None:
    """One session == one catalog row: the hot pass must not be refused.

    The catalog policy refuses re-registering a closed observation; a
    calibration pass appends to the session file, so it re-opens it.
    """
    from bingo_sdhdf_files.adapters.postgres import PostgresObservationRegistry

    registry = PostgresObservationRegistry(f"sqlite:///{tmp_path / 'catalog.db'}")
    registry.initialize()
    metadata = _metadata_file(tmp_path)
    output = tmp_path / "session.hdf"

    _record(
        SdhdfRecordSink(
            output, metadata, nchannels=_NCHANNELS, calibration_mode="sky", registry=registry
        )
    )
    _record(
        SdhdfRecordSink(
            output, metadata, nchannels=_NCHANNELS, calibration_mode="hot", registry=registry
        )
    )

    assert [observation.name for observation in registry.list_observations()] == ["session"]
