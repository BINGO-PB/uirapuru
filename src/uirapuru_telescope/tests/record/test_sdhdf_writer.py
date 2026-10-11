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
from uirapuru_catalog.domain.enums import PassKind, RunStatus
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
from uirapuru_record.adapters.sdhdf_writer import (
    EXISTING_APPEND,
    EXISTING_OVERWRITE,
    SdhdfRecordSink,
)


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
    assert run.status is RunStatus.COMPLETED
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


def test_sink_stamps_the_start_when_the_recording_began(
    tmp_path: Path, metadata_file: Path
) -> None:
    """``UTC_START`` is the session start, not the first flush.

    The first flush can be minutes after the recording began
    (``flush_seconds``, 300 s by default), and stamping the start there moved
    ``UTC_START`` -- and with it the derived ``INTEGRATION_TIME`` and the run's
    own dates -- by exactly that much. Measured +302 s and +303 s on the two
    30-minute takes of 2026-09-21, which is what made a 1 s integration read as
    0,83 s in the product.
    """
    output = tmp_path / "obs.hdf"
    before = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    sink = SdhdfRecordSink(output, metadata_file, nchannels=16)
    after = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    # the wait stands in for everything that happens between the recorder
    # starting and its first flush: with the start taken at the flush, the stamp
    # lands at the end of this wait instead of inside the window above
    time.sleep(2.0)
    sink.add_frame(0, 1000.0, np.linspace(0.0, 1.0, 16, dtype="<f4"))
    sink.close()

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    header = np.asarray(document.find("metadata/primary_header").data)[0]
    parameters = np.asarray(document.find("beam_0/band_0/metadata/observation_parameters").data)[0]
    started = bytes(header["UTC_START"]).decode()
    ended = bytes(header["UTC_END"]).decode()

    stamp = datetime.fromisoformat(started)
    assert before <= stamp <= after
    assert datetime.fromisoformat(ended) >= stamp
    # and the observation's own time agrees with the primary header
    assert bytes(parameters["UTC"]).decode() == started


def test_sink_closes_an_empty_session_as_aborted(
    tmp_path: Path,
    metadata_file: Path,
    registrar: CatalogRunRegistrar,
    catalog: SqlCatalog,
) -> None:
    """A recording that landed no integration is not a completed observation.

    The runbook's success criterion is frames > 0; two zero-frame sessions were
    filed as ``completed`` on 2026-09-21 because nothing checked it.
    """
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=64, registrar=registrar)

    result = sink.close()

    assert result.frames == 0
    assert result.valid is True
    assert result.registered is True
    assert catalog.get_run(name="obs").status is RunStatus.ABORTED
    assert output.is_file()  # the file is real: it is the run's record


def test_sink_refuses_to_overwrite_a_recorded_file(
    tmp_path: Path,
    metadata_file: Path,
    registrar: CatalogRunRegistrar,
    catalog: SqlCatalog,
) -> None:
    """One file is one run: the catalog froze its hash, so a second session asks.

    The SDHDF path is deterministic, so a re-run used to overwrite the file whose
    hash the catalog had recorded -- and ``verify`` then reported a mismatch only
    the operator could explain.
    """
    output = tmp_path / "obs.hdf"
    first = SdhdfRecordSink(output, metadata_file, nchannels=64, registrar=registrar)
    for index in range(2):
        first.add_frame(index, float(index), np.ones(64, dtype="<f4"))
    assert first.close().valid is True
    recorded = catalog.get_run(name="obs")
    digest = sha256_file(output)

    second = SdhdfRecordSink(output, metadata_file, nchannels=64, registrar=registrar)
    second.add_frame(0, 9.0, np.zeros(64, dtype="<f4"))
    with pytest.raises(FileExistsError) as refusal:
        second.close()

    assert "recorded run" in str(refusal.value)
    assert sha256_file(output) == digest  # nothing was written
    assert catalog.get_run(name="obs").sdhdf_sha256 == recorded.sdhdf_sha256


def test_a_deliberate_overwrite_starts_a_new_session(
    tmp_path: Path,
    metadata_file: Path,
    registrar: CatalogRunRegistrar,
    catalog: SqlCatalog,
) -> None:
    """``--force`` means the operator knows: the file is replaced and re-hashed."""
    output = tmp_path / "obs.hdf"
    first = SdhdfRecordSink(output, metadata_file, nchannels=64, registrar=registrar)
    for index in range(2):
        first.add_frame(index, float(index), np.ones(64, dtype="<f4"))
    assert first.close().valid is True

    second = SdhdfRecordSink(
        output,
        metadata_file,
        nchannels=64,
        registrar=registrar,
        existing=EXISTING_OVERWRITE,
    )
    second.add_frame(0, 9.0, np.zeros(64, dtype="<f4"))
    assert second.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (1, 1, 64, 1)  # the first session's rows are gone
    assert catalog.get_run(name="obs").sdhdf_sha256 == sha256_file(output)


def test_an_append_keeps_the_integrations_already_in_the_file(
    tmp_path: Path,
    metadata_file: Path,
    registrar: CatalogRunRegistrar,
    catalog: SqlCatalog,
) -> None:
    """``--append`` adds a pass to the same file, it does not restart it."""
    output = tmp_path / "obs.hdf"
    first = SdhdfRecordSink(output, metadata_file, nchannels=64, registrar=registrar)
    for index in range(3):
        first.add_frame(index, float(index), np.ones(64, dtype="<f4"))
    assert first.close().valid is True

    second = SdhdfRecordSink(
        output,
        metadata_file,
        nchannels=64,
        registrar=registrar,
        existing=EXISTING_APPEND,
    )
    second.add_frame(0, 9.0, np.zeros(64, dtype="<f4"))
    assert second.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (4, 1, 64, 1)
    values = np.asarray(node.data)[:, 0, 0, 0]
    np.testing.assert_allclose(values[:3], 1.0)  # the first session, kept
    assert values[3] == 0.0  # the integration this pass added

    band = np.asarray(document.find("beam_0/metadata/band_parameters").data)[0]
    assert int(band["NUMBER_OF_INTEGRATIONS"]) == 4
    assert catalog.get_run(name="obs").sdhdf_sha256 == sha256_file(output)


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
    # one row per chunk, plus the row that closes the session (engine ADR-0011)
    assert len(history) == 5
    assert all(entry.process == "uirapuru_record" for entry in history)
    assert history[0].description == "chunk 1: 3 frames flushed"
    assert history[3].description == "chunk 4: 10 frames flushed"
    assert history[-1].description.startswith("session closed: 10 integration(s)")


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


class _RecordingLog:
    """Minimal logger: keeps what was warned, so a test can assert it."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def info(self, *args: object, **kwargs: object) -> None:
        del args, kwargs

    def error(self, *args: object, **kwargs: object) -> None:
        del args, kwargs

    def warning(self, message: str, *args: object) -> None:
        self.warnings.append(message % args if args else message)


def test_sink_writes_every_product_on_the_product_axis(tmp_path: Path, metadata_file: Path) -> None:
    """One frame is one integration: all four products land in ``data``.

    Dimension 1 is the schema's ``PRODUCT_TYPE`` axis and the dataset's own
    ``PRODUCT_TYPE`` attribute names it -- the field that carries the fact
    ``band_parameters.POLARISATION_TYPE`` (``|S4``) cannot spell.
    """
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=8)
    frames = np.arange(2 * 4 * 8, dtype="<f4").reshape(2, 4, 8)
    for index in range(2):
        sink.add_frame(index, 1.0 + index, frames[index])

    assert sink.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (2, 4, 8, 1)
    np.testing.assert_allclose(np.asarray(node.data)[:, :, :, 0], frames)
    assert node.attributes["PRODUCT_TYPE"].value == "xx,yy,re_xy,im_xy"
    # the diagnostic flat view is *one* row, and it says so
    assert node.attributes["NUMBER_OF_BINS"].value == "1"


def test_sink_names_the_axis_with_the_session_selection(
    tmp_path: Path, metadata_file: Path
) -> None:
    """The names follow what the session asked for, and so does their order."""
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=8, products=("re_xy", "xx"))
    frames = np.arange(2 * 8, dtype="<f4").reshape(2, 8)
    sink.add_frame(0, 1.0, frames)

    assert sink.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (1, 2, 8, 1)
    np.testing.assert_allclose(np.asarray(node.data)[0, :, :, 0], frames)
    assert node.attributes["PRODUCT_TYPE"].value == "re_xy,xx"


def test_sink_leaves_the_product_axis_unnamed_when_the_stream_disagrees(
    tmp_path: Path, metadata_file: Path
) -> None:
    """A count the session did not declare is reported, not mislabelled."""
    log = _RecordingLog()
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=8, log=log)
    sink.add_frame(0, 1.0, np.ones(8, dtype="<f4"))  # one row, four declared

    assert sink.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (1, 1, 8, 1)
    assert node.attributes["PRODUCT_TYPE"].value is None
    assert any("the stream carries 1 product(s)" in message for message in log.warnings)


def test_sink_reports_a_plan_declaring_another_product_count(
    tmp_path: Path, metadata_file: Path
) -> None:
    """``NUMBER_OF_POLARISATIONS`` sizes dimension 1: it has to agree."""
    log = _RecordingLog()
    metadata = json.loads(metadata_file.read_text())
    metadata["band"]["NUMBER_OF_POLARISATIONS"] = 1
    declared = tmp_path / "one_product.json"
    declared.write_text(json.dumps(metadata))

    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, declared, nchannels=8, log=log)
    sink.add_frame(0, 1.0, np.ones((4, 8), dtype="<f4"))

    assert sink.close().valid is True
    assert any("declares 1 product(s)" in message for message in log.warnings)


def test_sink_keeps_the_product_axis_of_the_first_frame(
    tmp_path: Path, metadata_file: Path
) -> None:
    """Frames that contradict each other are reported once, not written twice."""
    log = _RecordingLog()
    output = tmp_path / "obs.hdf"
    sink = SdhdfRecordSink(output, metadata_file, nchannels=8, log=log)
    sink.add_frame(0, 1.0, np.ones((2, 8), dtype="<f4"))
    sink.add_frame(1, 2.0, np.ones((3, 8), dtype="<f4"))

    assert sink.close().valid is True

    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape == (2, 2, 8, 1)
    assert any("frames disagree on the product count" in message for message in log.warnings)
