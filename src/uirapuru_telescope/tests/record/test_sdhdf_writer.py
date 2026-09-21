"""src/uirapuru_telescope/tests/record/test_sdhdf_writer.py

The SDHDF sink: accumulates frames, writes a valid SDHDF waterfall and records
the run, its pass and the hashed product in the telescope catalog.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from bingo_sdhdf import factory as sdhdf_factory
from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.application.hashing import sha256_file, sha256_text
from uirapuru_catalog.domain.enums import PassKind
from uirapuru_catalog.domain.models import (
    BackendModeDraft,
    ControlSoftwareDraft,
    FirmwareImageDraft,
    RegisterMapDraft,
)

from uirapuru_record.adapters.catalog_registry import (
    CatalogRunRegistrar,
    CatalogSettings,
)
from uirapuru_record.adapters.sdhdf_writer import SdhdfRecordSink


def test_sink_writes_valid_sdhdf_and_registers(
    tmp_path: Path,
    metadata_file: Path,
    registrar: CatalogRunRegistrar,
    catalog: SqlCatalog,
) -> None:
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(
        output, metadata_file, nchannels=1024, registrar=registrar, observer="operator"
    )
    for index in range(5):
        sink.add_frame(index, 1000.0 + index, np.linspace(0.0, 1.0, 1024, dtype="<f4"))

    result = sink.close()
    assert result.frames == 5
    assert result.valid is True
    assert result.registered is True
    assert result.run_id is not None

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (5, 1, 1024, 1)

    run = catalog.get_run(name="obs")
    assert run.id == result.run_id
    assert run.utc_end is not None
    assert run.sdhdf_path == str(output)
    assert run.sdhdf_sha256 == sha256_file(output)
    assert run.project_id is not None
    assert run.observer_id is not None
    products = catalog.list_products(run_name="obs")
    assert [product.name for product in products] == ["obs.hdf"]
    assert products[0].sdhdf_class == "astronomy_data"
    passes = catalog.list_passes(run_name="obs")
    assert [(item.ordinal, item.kind) for item in passes] == [(1, PassKind.SKY)]


def test_sink_without_registrar(tmp_path: Path, metadata_file: Path) -> None:
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=256)
    sink.add_frame(0, 1.0, np.zeros(256, dtype="<f4"))
    result = sink.close()
    assert result.frames == 1
    assert result.valid is True
    assert result.registered is False
    assert result.run_id is None
    assert result.registration_error is None


def test_sink_fills_the_facts_only_known_at_the_end(tmp_path: Path, metadata_file: Path) -> None:
    """``UTC_END``, the counts, the integration time and the versions land.

    The engine fills the file from the observation metadata when it creates it;
    everything the observation only knows at the end has to be written on close
    or the file keeps the schema's ``None``/zero defaults.
    """
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=1024)
    for index in range(4):
        sink.add_frame(index, 1000.0 + 2.0 * index, np.ones(1024, dtype="<f4"))
    assert sink.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    header = np.asarray(document.find("metadata/primary_header").data)[0]
    assert header["UTC_END"].decode() != "None"

    band = np.asarray(document.find("beam_0/metadata/band_parameters").data)[0]
    assert int(band["NUMBER_OF_INTEGRATIONS"]) == 4
    assert int(band["PARTIAL_NUMBER_OF_INTEGRATIONS"]) == 0
    assert int(band["NUMBER_OF_CHANNELS"]) == 1024

    observed = np.asarray(document.find("beam_0/band_0/metadata/observation_parameters").data)[0]
    assert observed["UTC"].decode() != "None"
    assert float(observed["INTEGRATION_TIME"]) == pytest.approx(2.0)

    controller = np.asarray(document.find("configuration/controller_configuration").data)[0]
    assert controller["ACQUISITION_SOFTWARE_NAME"].decode() == "uirapuru_telescope"

    versions = np.asarray(document.find("metadata/software_versions").data)
    assert "uirapuru_record" in {row["PROCESS"].decode() for row in versions}
    assert "bingo_sdhdf" in {row["PROCESS"].decode() for row in versions}


def test_integration_time_follows_the_session_clock(tmp_path: Path, metadata_file: Path) -> None:
    """A session long enough to measure is timed by its own clock.

    The SPEAD tick scale of this design is unresolved (the ticks advance
    ~12.5e6/s while ``ts_scale`` says 32768), so the frames' own timestamps are
    only a fallback: what the product reports is the cadence the observation
    actually had.
    """
    output = tmp_path / "obs.hdf"
    # the sink takes UTC_START from the metadata at its first flush, and the
    # engine refuses to invent a start: back-date it to get a session long
    # enough (20 s) for the clock to be the better measure
    metadata = json.loads(metadata_file.read_text())
    metadata["observation"]["UTC_START"] = (datetime.now(UTC) - timedelta(seconds=20)).strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    started = tmp_path / "backdated.json"
    started.write_text(json.dumps(metadata))
    sink = SdhdfRecordSink(output, started, nchannels=1024)
    for index in range(10):
        # frames 1 s apart by their own clock, inside a session lasting 20 s
        sink.add_frame(index, 1000.0 + index, np.ones(1024, dtype="<f4"))
    assert sink.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    observed = np.asarray(document.find("beam_0/band_0/metadata/observation_parameters").data)[0]
    assert float(observed["INTEGRATION_TIME"]) == pytest.approx(2.0, abs=0.3)


def test_sink_checkpoints_on_a_time_interval(tmp_path: Path, metadata_file: Path) -> None:
    """A long session checkpoints: the file exists before the session ends.

    Without a time trigger the sink holds every frame until ``close`` -- an
    unattended two-hour session would have nothing on disk to lose, or to
    recover.
    """
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=64, flush_seconds=0.05)
    sink.add_frame(0, 1.0, np.ones(64, dtype="<f4"))
    assert not output.is_file()  # nothing to flush yet
    time.sleep(0.08)
    sink.add_frame(1, 2.0, np.ones(64, dtype="<f4"))
    assert output.is_file()  # the interval elapsed: it dumped
    assert sink.chunk_count() == 1
    result = sink.close()
    assert result.valid is True
    assert sink.chunk_count() == 1  # nothing was left to flush
    # and the runtime facts are written even without a final flush
    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    header = np.asarray(document.find("metadata/primary_header").data)[0]
    assert header["UTC_END"].decode() != "None"


def test_frequency_axis_is_the_design_grid(tmp_path: Path, metadata_file: Path) -> None:
    """The axis is the real FFT grid, not a range invented by the writer.

    375 MHz over 1024 channels, centred on the DDC's 1120 MHz: 366.21 kHz per
    channel, symmetric about the centre (the spectrum's own mirror axis).
    """
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=1024)
    sink.add_frame(0, 1.0, np.ones(1024, dtype="<f4"))
    assert sink.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    frequency = np.asarray(document.find("beam_0/band_0/astronomy_data/frequency").data)
    assert frequency.shape == (1, 1024)
    axis = frequency[0].astype("f8")
    half = 511.5 * 375.0 / 1024.0
    assert axis[0] == pytest.approx(1120.0 - half, abs=1e-3)
    assert axis[-1] == pytest.approx(1120.0 + half, abs=1e-3)
    assert np.allclose(axis[1:] - axis[:-1], 375.0 / 1024.0, atol=1e-4)
    assert (axis + axis[::-1]).mean() == pytest.approx(2.0 * 1120.0, abs=1e-2)


class _BrokenRegistrar:
    """A registrar whose catalog is down (the failure mode that matters)."""

    def start_run(self, **kwargs: object) -> object:
        raise RuntimeError("catalog is down")

    def start_pass(self, **kwargs: object) -> object:
        raise AssertionError("start_pass must not run when start_run failed")

    def finish_run(self, **kwargs: object) -> object:
        raise AssertionError("finish_run must not run when start_run failed")


def test_registration_failure_keeps_the_recording(tmp_path: Path, metadata_file: Path) -> None:
    """A catalog outage must not cost the SDHDF file that was recorded."""
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=256, registrar=_BrokenRegistrar())
    sink.add_frame(0, 1.0, np.zeros(256, dtype="<f4"))

    result = sink.close()

    assert result.registered is False
    assert result.run_id is None
    assert result.registration_error is not None
    assert "catalog is down" in result.registration_error
    assert output.is_file()
    assert sdhdf_factory.validate_sdhdf(output, version="bingo-1.0").ok


def test_sink_records_backend_and_mode(
    tmp_path: Path, metadata_file: Path, catalog_url: str
) -> None:
    """The run answers which board and which bitstream produced it (F2)."""
    catalog = SqlCatalog(catalog_url)
    catalog.initialize()
    site = catalog.ensure_site(
        name="Uirapuru",
        latitude_deg=-7.2719,
        longitude_deg=-36.8383,
        elevation_m=550.0,
        timezone="America/Fortaleza",
    )
    facility = catalog.ensure_facility(site_id=site.id, name="Uirapuru")
    backend = catalog.ensure_backend(facility_id=facility.id, name="skarab_01")
    bitstream = tmp_path / "design.fpg"
    bitstream.write_bytes(b"firmware")
    firmware = catalog.register_firmware(
        FirmwareImageDraft(name="design", path=str(bitstream), sha256=sha256_file(bitstream))
    )
    catalog.register_register_map(
        RegisterMapDraft(
            firmware_sha256=firmware.sha256,
            path=str(tmp_path / "design.yaml"),
            sha256=sha256_text("registers"),
        )
    )
    software = catalog.register_control_software(
        ControlSoftwareDraft(
            name="design",
            path=str(tmp_path / "design.py"),
            sha256=sha256_text("script"),
        )
    )
    mode = catalog.define_backend_mode(
        BackendModeDraft(
            facility_id=facility.id,
            name="design",
            firmware_sha256=firmware.sha256,
            register_map_sha256="",
            control_software_sha256=software.sha256,
        )
    )
    registrar = CatalogRunRegistrar.from_settings(
        CatalogSettings(db_url=catalog_url, backend="skarab_01", mode="design")
    )
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=256, registrar=registrar)
    sink.add_frame(0, 1.0, np.zeros(256, dtype="<f4"))

    result = sink.close()

    run = catalog.get_run(name="obs")
    assert result.registration_error is None
    assert run.backend_id == backend.id
    assert run.mode_id == mode.id


def test_sink_registers_without_the_link_when_the_mode_is_unknown(
    tmp_path: Path, metadata_file: Path, catalog_url: str
) -> None:
    """An unregistered mode costs the link, never the recording or its row."""
    registrar = CatalogRunRegistrar.from_settings(CatalogSettings(db_url=catalog_url, mode="ghost"))
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=256, registrar=registrar)
    sink.add_frame(0, 1.0, np.zeros(256, dtype="<f4"))

    result = sink.close()

    assert result.registered is True
    assert result.registration_error is None
    assert output.is_file()
    assert sdhdf_factory.validate_sdhdf(output, version="bingo-1.0").ok
    assert SqlCatalog(catalog_url).get_run(name="obs").mode_id is None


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
