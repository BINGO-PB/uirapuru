"""src/uirapuru_telescope/tests/record/test_sdhdf_writer.py

The SDHDF sink: accumulates frames, writes a valid SDHDF waterfall and
registers the observation/product in the catalog on close.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from bingo_sdhdf import factory as sdhdf_factory
from bingo_sdhdf_files.adapters.postgres import PostgresObservationRegistry

from uirapuru_record.adapters.sdhdf_writer import SdhdfRecordSink


def test_sink_writes_valid_sdhdf_and_registers(tmp_path: Path, metadata_file: Path) -> None:
    registry = PostgresObservationRegistry(f"sqlite:///{tmp_path / 'catalog.db'}")
    registry.initialize()
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(
        output, metadata_file, nchannels=1024, registry=registry, observer="operator"
    )
    for index in range(5):
        sink.add_frame(index, 1000.0 + index, np.linspace(0.0, 1.0, 1024, dtype="<f4"))

    result = sink.close()
    assert result.frames == 5
    assert result.valid is True
    assert result.registered is True
    assert result.observation_id is not None

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (5, 1, 1024, 1)

    closed = next(obs for obs in registry.list_observations() if obs.name == "obs")
    assert closed.date_end is not None
    assert "obs.hdf" in (closed.products or "")
    assert closed.observer == "operator"


def test_sink_without_registry(tmp_path: Path, metadata_file: Path) -> None:
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=256)
    sink.add_frame(0, 1.0, np.zeros(256, dtype="<f4"))
    result = sink.close()
    assert result.frames == 1
    assert result.valid is True
    assert result.registered is False


def test_sink_chunked_flush_records_history(tmp_path: Path, metadata_file: Path) -> None:
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=256, flush_interval=3)
    for index in range(10):
        sink.add_frame(index, float(index), np.zeros(256, dtype="<f4"))

    result = sink.close()
    # 3 flushes during add (3/6/9 frames) + 1 final flush on close
    assert sink.chunk_count() == 4
    assert result.frames == 10
    assert result.valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (10, 1, 256, 1)

    history = sdhdf_factory.query_history(output)
    assert len(history) == 4
    assert all(entry.process == "uirapuru_record" for entry in history)
    assert history[0].description == "chunk 1: 3 frames flushed"
    assert history[-1].description == "chunk 4: 10 frames flushed"


def test_sink_compression_preserved_after_flush(tmp_path: Path, metadata_file: Path) -> None:
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(
        output, metadata_file, nchannels=256, flush_interval=4, compression="gzip"
    )
    for index in range(8):
        sink.add_frame(index, float(index), np.zeros(256, dtype="<f4"))
    result = sink.close()
    assert result.valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.compression == "gzip"
