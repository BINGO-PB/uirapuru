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
        assert times[0] == pytest.approx(60000.0)
        assert times[1] == pytest.approx(60000.0 + 0.5 / 86400.0)
        # days: the array is MJD, as the schema's time axis declares
        assert handle[TIME].attrs["UNIT"][0][2] == b"d"
        # and that axis is attached to the waterfall's time dimension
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
        assert handle[TIME][0] == pytest.approx(60000.0)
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
        assert float(handle[TIME][0]) == pytest.approx(60000.0)
        assert float(handle[TIME][-1]) == pytest.approx(60000.0 + 11.0 / 86400.0)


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
