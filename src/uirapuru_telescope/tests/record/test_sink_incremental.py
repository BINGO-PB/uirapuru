"""src/uirapuru_telescope/tests/record/test_sink_incremental.py

What the sink writes beyond the waterfall: the time of every integration, the
lifecycle status at the end of the session, and the fact that a flush appends
instead of rewriting what is already recorded.

Three review findings met here (engine ADR-0011): a file that could not say when
each integration happened, a flush that used to rewrite everything recorded so
far, and a session that could not say whether it had ended. These tests pin the
file's contents against the frames that produced it.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import h5py
import numpy as np
import pytest
from bingo_sdhdf import factory as sdhdf_factory

from uirapuru_record.adapters.sdhdf_writer import EXISTING_APPEND, SdhdfRecordSink

BAND = "beam_0/band_0"
DATA = f"{BAND}/astronomy_data/data"
TIME = f"{BAND}/astronomy_data/time"
FREQ = f"{BAND}/astronomy_data/frequency"
HEADER = "metadata/primary_header"
#: UNIX seconds == MJD 60000.0 (a round anchor for the assertions below).
_UNIX_OF_MJD_60000 = (60000.0 - 40587.0) * 86400.0


def _sink(tmp_path: Path, metadata_file: Path, **kwargs: object) -> SdhdfRecordSink:
    return SdhdfRecordSink(tmp_path / "obs.hdf", metadata_file, nchannels=128, **kwargs)


def _axis_unix(handle: h5py.File) -> np.ndarray:
    """The time axis resolved to UNIX seconds, whatever unit it declares.

    A file written by the current engine counts **seconds since `UTC_START`**
    (engine ADR-0011 §3); one written before that revision carries **MJD days**.
    The recorder follows the file, so what these tests assert is the instant of
    each integration — the fact a reader recovers either way.
    """
    times = np.asarray(handle[TIME][:], dtype="f8")
    unit = handle[TIME].attrs["UNIT"][0][2].decode()
    if unit == "s":
        start = handle[HEADER][0]["UTC_START"].decode()
        origin = datetime.fromisoformat(start).replace(tzinfo=UTC).timestamp()
        return origin + times
    assert unit == "d", unit
    return (times - 40587.0) * 86400.0


def _rewrite_utc_start(metadata_file: Path, utc_start: str) -> None:
    """Point the template at another session start (the axis' origin)."""
    data = json.loads(metadata_file.read_text())
    data["observation"]["UTC_START"] = utc_start
    metadata_file.write_text(json.dumps(data))


def test_the_file_carries_the_time_of_every_integration(
    tmp_path: Path, metadata_file: Path
) -> None:
    """The spectra are a time series, not just an index."""
    sink = _sink(tmp_path, metadata_file)
    for index in range(4):
        sink.add_frame(index, _UNIX_OF_MJD_60000 + 0.5 * index, np.zeros(128, dtype="<f4"))
    sink.close()

    with h5py.File(tmp_path / "obs.hdf", "r") as handle:
        times = handle[TIME][:]
        assert times.shape[0] == handle[DATA].shape[0] == 4
        # the instant of every integration survives the axis' own scale
        assert _axis_unix(handle).tolist() == pytest.approx(
            [_UNIX_OF_MJD_60000 + 0.5 * index for index in range(4)], abs=1e-6
        )
        # seconds since UTC_START (current engine) or MJD days (pre-revision)
        assert handle[TIME].attrs["UNIT"][0][2] in (b"s", b"d")
        # and a sub-second cadence stays strictly increasing on the axis itself
        assert np.all(np.diff(np.asarray(times, dtype="f8")) > 0)
        # the axis is attached to the waterfall's time dimension
        assert list(handle[DATA].dims[0].keys())


def test_a_flush_only_appends_to_the_file(tmp_path: Path, metadata_file: Path) -> None:
    """A second flush grows the axes; it does not rebuild the file."""
    sink = _sink(tmp_path, metadata_file, flush_interval=2)
    for index in range(6):
        sink.add_frame(index, _UNIX_OF_MJD_60000 + index, np.zeros(128, dtype="<f4"))
    sink.close()

    assert sink.chunk_count() == 3
    with h5py.File(tmp_path / "obs.hdf", "r") as handle:
        assert handle[DATA].shape[0] == 6
        assert handle[TIME].shape[0] == 6
        assert handle[FREQ].shape[0] == 6
        # the first chunk is still the first chunk
        assert _axis_unix(handle)[0] == pytest.approx(_UNIX_OF_MJD_60000, abs=1e-6)
        # the layout the schema declares is what makes appending possible
        assert handle[DATA].maxshape[0] is None
        assert handle[DATA].chunks is not None


def test_appending_extends_a_file_that_is_already_there(
    tmp_path: Path, metadata_file: Path
) -> None:
    """``existing=append`` adds integrations without losing the earlier ones."""
    first = _sink(tmp_path, metadata_file)
    for index in range(3):
        first.add_frame(index, _UNIX_OF_MJD_60000 + index, np.zeros(128, dtype="<f4"))
    first.close()

    second = _sink(tmp_path, metadata_file, existing=EXISTING_APPEND)
    for index in range(2):
        second.add_frame(index, _UNIX_OF_MJD_60000 + 10 + index, np.zeros(128, dtype="<f4"))
    second.close()

    with h5py.File(tmp_path / "obs.hdf", "r") as handle:
        assert handle[DATA].shape[0] == 5
        assert handle[TIME].shape[0] == 5
        assert _axis_unix(handle)[0] == pytest.approx(_UNIX_OF_MJD_60000, abs=1e-6)
        assert _axis_unix(handle)[-1] == pytest.approx(_UNIX_OF_MJD_60000 + 11.0, abs=1e-6)


def test_a_second_pass_keeps_the_origin_of_the_file(tmp_path: Path, metadata_file: Path) -> None:
    """The axis counts from the session's UTC_START, not from this pass'.

    A calibration pass -- or ``existing=append`` -- opens a file whose axis is
    already anchored. Re-basing it on the metadata this pass happens to carry
    would put two origins on one axis, so the file's own start wins.
    """
    first = _sink(tmp_path, metadata_file)
    for index in range(2):
        first.add_frame(index, _UNIX_OF_MJD_60000 + index, np.zeros(128, dtype="<f4"))
    first.close()

    _rewrite_utc_start(metadata_file, "2025-01-01T00:00:00")
    second = _sink(tmp_path, metadata_file, existing=EXISTING_APPEND)
    second.add_frame(0, _UNIX_OF_MJD_60000 + 100, np.zeros(128, dtype="<f4"))
    second.close()

    with h5py.File(tmp_path / "obs.hdf", "r") as handle:
        assert _axis_unix(handle).tolist() == pytest.approx(
            [_UNIX_OF_MJD_60000, _UNIX_OF_MJD_60000 + 1, _UNIX_OF_MJD_60000 + 100],
            abs=1e-6,
        )


def test_the_session_states_that_it_ended(tmp_path: Path, metadata_file: Path) -> None:
    """After a normal close the file says so — an interrupted one does not."""
    sink = _sink(tmp_path, metadata_file)
    sink.add_frame(0, _UNIX_OF_MJD_60000, np.zeros(128, dtype="<f4"))
    sink.close()

    with h5py.File(tmp_path / "obs.hdf", "r") as handle:
        header = handle[HEADER][0]
        assert header["OBSERVATION_STATUS"] == b"closed"
        assert header["UTC_END"] != b"None"

    report = sdhdf_factory.inspect_sdhdf(tmp_path / "obs.hdf")
    assert not any("OBSERVATION_STATUS" in problem for problem in report.problems)


def test_a_session_left_open_is_still_open(tmp_path: Path, metadata_file: Path) -> None:
    """The next pass adds to this file, so it must not look finished."""
    sink = _sink(tmp_path, metadata_file, leave_open=True)
    sink.add_frame(0, _UNIX_OF_MJD_60000, np.zeros(128, dtype="<f4"))
    sink.close()

    with h5py.File(tmp_path / "obs.hdf", "r") as handle:
        assert handle[HEADER][0]["OBSERVATION_STATUS"] == b"open"


def test_a_session_that_recorded_nothing_is_aborted(tmp_path: Path, metadata_file: Path) -> None:
    """No frames is not a completed observation, whatever the run says."""
    sink = _sink(tmp_path, metadata_file)
    sink.close()

    with h5py.File(tmp_path / "obs.hdf", "r") as handle:
        assert handle[HEADER][0]["OBSERVATION_STATUS"] == b"aborted"
