"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/adapters/sdhdf_writer.py

SDHDF sink: accumulates the received spectra and writes an SDHDF file (via
``bingo_sdhdf``) with the waterfall payload. The acquisition cycle is
**chunked** — every ``flush_interval`` frames or ``flush_seconds`` seconds the
waterfall is persisted and a
``metadata/history`` line is appended recording the flush. On close the
remaining frames are flushed, ``UTC_END`` is auto-populated, and — when a
registrar is provided — the run, its pass and its product are recorded in the
telescope catalog (ADR-0011), the product carrying the SHA-256 of the file as
written.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import importlib.metadata
import json
import socket
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from bingo_sdhdf import factory as sdhdf_factory
from bingo_sdhdf.application.history import HistoryRecorder
from bingo_sdhdf.application.rows import coerce_value
from uirapuru_catalog.domain.enums import PassKind, SourceKind, StreamTransport

from uirapuru_record.adapters.catalog_registry import sdhdf_product_draft
from uirapuru_record.ports.registrar import RunRegistrarPort
from uirapuru_record.ports.sink import SinkResult

_UTC_FORMAT = "%Y-%m-%dT%H:%M:%S"

#: observation modes that fill ``calibrator_data`` instead of ``astronomy_data``
_CALIBRATION_LOADS = ("hot", "warm", "cold")
_ASTRONOMY_DATA_PATH = "beam_0/band_0/astronomy_data/data"
_CALIBRATOR_DATA_PATH = "beam_0/band_0/calibrator_data/data"
_ASTRONOMY_FREQ_PATH = "beam_0/band_0/astronomy_data/frequency"
_CALIBRATOR_FREQ_PATH = "beam_0/band_0/calibrator_data/frequency"
_PRIMARY_HEADER_PATH = "metadata/primary_header"
_BAND_PARAMETERS_PATH = "beam_0/metadata/band_parameters"
_OBSERVATION_PARAMETERS_PATH = "beam_0/band_0/metadata/observation_parameters"
_CONTROLLER_CONFIGURATION_PATH = "configuration/controller_configuration"
_SOFTWARE_VERSIONS_PATH = "metadata/software_versions"

#: the decimation-8 design's grid (centre MHz, width MHz): used when the
#: observation metadata does not describe the band, so the axis is never made up
_DEFAULT_BAND_MHZ = (1120.0, 375.0)

#: distributions recorded in ``metadata/software_versions``, as (process, package)
_SOFTWARE_DISTRIBUTIONS = (
    ("uirapuru_record", "uirapuru-record"),
    ("uirapuru_acquire", "uirapuru-acquire"),
    ("uirapuru_control", "uirapuru-control"),
    ("uirapuru_orchestrator", "uirapuru-orchestrator"),
    ("bingo_sdhdf", "bingo-sdhdf"),
)


def _distribution_version(distribution: str) -> str:
    """Installed version of ``distribution``, or ``"unknown"``."""
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _software_rows() -> list[dict[str, object]]:
    """One ``metadata/software_versions`` row per distribution in the pipeline."""
    return [
        {
            "PROCESS": process,
            "SOFTWARE": distribution,
            "SOFTWARE_VERSION": _distribution_version(distribution),
        }
        for process, distribution in _SOFTWARE_DISTRIBUTIONS
    ]


def _set_row_values(document, path: str, values: Mapping[str, object]) -> None:
    """Write ``values`` into row 0 of the table at ``path``.

    Fields the schema does not declare are ignored -- the schema stays the
    source of truth -- and each value is coerced with the engine's own rule, so
    a timestamp lands as the ``|S19`` bytes the table expects. A table with no
    rows yet is left alone: the engine owns its shape.
    """
    node = document.find(path)
    if node is None:
        return
    rows = np.asarray(node.data)
    if rows.size == 0:
        return
    for name, value in values.items():
        if name in rows.dtype.names:
            rows[name] = coerce_value(value, rows.dtype[name])
    node.data = rows
    node.shape = tuple(rows.shape)


def _append_rows(document, path: str, values: Sequence[Mapping[str, object]]) -> None:
    """Append rows to a table that starts empty (``software_versions``)."""
    node = document.find(path)
    if node is None:
        return
    current = np.asarray(node.data)
    array = np.zeros(len(current) + len(values), dtype=current.dtype)
    if current.size:
        array[: len(current)] = current
    for offset, row in enumerate(values, start=len(current)):
        for name, value in row.items():
            if name in array.dtype.names:
                array[offset][name] = coerce_value(value, array.dtype[name])
    node.data = array
    node.shape = tuple(array.shape)


def _mark_calibration(document, calibration: bool) -> None:
    """Flip ``primary_header.CALIBRATION_MODE`` on an existing session file.

    The first pass creates the file with the flag already set; a calibration
    pass appended to an existing file has to update the header row.
    """
    node = document.find(_PRIMARY_HEADER_PATH)
    rows = np.asarray(node.data)
    if rows.size == 0 or "CALIBRATION_MODE" not in rows.dtype.names:
        return
    value = coerce_value("ON" if calibration else "OFF", rows.dtype["CALIBRATION_MODE"])
    rows["CALIBRATION_MODE"] = value
    node.data = rows
    node.shape = tuple(rows.shape)


def _pass_kind(calibration_mode: str) -> PassKind:
    """Map the recorder's ``calibration_mode`` to the catalog's pass kind."""
    try:
        return PassKind(calibration_mode.lower())
    except ValueError as exc:
        expected = ", ".join(kind.value for kind in PassKind)
        raise ValueError(
            f"unknown calibration mode {calibration_mode!r}: expected one of {expected}"
        ) from exc


def _now_utc() -> str:
    return datetime.now(UTC).strftime(_UTC_FORMAT)


def _parse_dt(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value


def _as_float(value: object) -> float:
    """``value`` as a float, or ``0.0`` when it is absent or not numeric."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    return float(value)


class SdhdfRecordSink:
    """Accumulates frames and writes an SDHDF file, flushing in chunks."""

    def __init__(
        self,
        output_path: str | Path,
        metadata_path: str | Path,
        *,
        nchannels: int = 1024,
        beams: int = 1,
        bands: int = 1,
        registrar: RunRegistrarPort | None = None,
        observer: str | None = None,
        calibration_mode: str = "sky",
        source: SourceKind | None = None,
        stream_transport: StreamTransport | None = None,
        flush_interval: int | None = None,
        flush_seconds: float | None = None,
        compression: str | None = None,
        log=None,
    ) -> None:
        self._output = Path(output_path)
        self._metadata_path = Path(metadata_path)
        self._nchannels = nchannels
        self._beams = beams
        self._bands = bands
        self._registrar = registrar
        self._observer = observer
        self._source = source
        self._stream_transport = stream_transport
        self._calibration_mode = calibration_mode
        self._calibration = calibration_mode in _CALIBRATION_LOADS
        self._data_path = _CALIBRATOR_DATA_PATH if self._calibration else _ASTRONOMY_DATA_PATH
        self._freq_path = _CALIBRATOR_FREQ_PATH if self._calibration else _ASTRONOMY_FREQ_PATH
        self._flush_interval = flush_interval
        self._flush_seconds = flush_seconds
        self._last_flush: float | None = None
        self._compression = compression
        self._log = log
        self._frames: list[tuple[int, float, np.ndarray]] = []
        self._flushed_count = 0
        self._chunks = 0
        self._initialized = False
        self._start: str | None = None
        self._metadata: dict[str, object] | None = None

    def add_frame(self, acc_n: int, timestamp: float, spectrum: np.ndarray) -> None:
        self._frames.append((acc_n, timestamp, np.asarray(spectrum, dtype="<f4")))
        if self._flush_due():
            self.flush()

    def _flush_due(self) -> bool:
        """True when the pending frames reached either of the flush triggers.

        The frame count is exact but rate-dependent -- a board delivering one
        heap per second would take hours to reach it -- while the time trigger
        bounds what an unattended session can lose. Both are off when unset.
        """
        pending = len(self._frames) - self._flushed_count
        if self._flush_interval and pending >= self._flush_interval:
            return True
        if self._flush_seconds is None:
            return False
        now = time.monotonic()
        if self._last_flush is None:
            self._last_flush = now
            return False
        return (now - self._last_flush) >= self._flush_seconds

    def frame_count(self) -> int:
        return len(self._frames)

    def chunk_count(self) -> int:
        return self._chunks

    def flush(self) -> None:
        """Persist the current waterfall and append a history line."""
        self._ensure_file()
        document = sdhdf_factory.read_sdhdf(self._output, lazy=False)
        self._write_waterfall_into(document)
        _mark_calibration(document, self._calibration)
        self._chunks += 1
        HistoryRecorder(document).record_history(
            process="uirapuru_record",
            description=self._history_description(),
            host=socket.gethostname(),
            date=_now_utc(),
        )
        sdhdf_factory.write_sdhdf(document, self._output)
        self._flushed_count = len(self._frames)
        self._last_flush = time.monotonic()
        if self._log is not None:
            self._log.info("flushed chunk %d (%d frames)", self._chunks, len(self._frames))

    def _history_description(self) -> str:
        """History line for a flush, naming the load when calibrating."""
        text = f"chunk {self._chunks}: {len(self._frames)} frames flushed"
        if self._calibration:
            return f"{text} (calibration load: {self._calibration_mode.upper()})"
        return text

    def close(self) -> SinkResult:
        if len(self._frames) > self._flushed_count or not self._initialized:
            self.flush()
        self._finalize_metadata()
        report = sdhdf_factory.validate_sdhdf(self._output, version="bingo-1.0")
        if self._log is not None:
            self._log.info("SDHDF valid: %s (%d issues)", report.ok, len(report.errors))
        return self._finalize(report.ok)

    def _finalize_metadata(self) -> None:
        """Write the facts that only exist once the observation is over.

        ``UTC_END``, the integration counts, the measured integration time, the
        software identity and the ``software_versions`` rows are all runtime
        facts: the engine fills the file from the observation metadata when it
        creates it, so they are written here -- after the last flush -- in a
        single pass over the file.
        """
        if not self._output.is_file():
            return
        document = sdhdf_factory.read_sdhdf(self._output, lazy=False)
        started, ended = self._start or _now_utc(), _now_utc()
        _set_row_values(document, _PRIMARY_HEADER_PATH, {"UTC_END": ended})
        _set_row_values(
            document,
            _BAND_PARAMETERS_PATH,
            {
                "NUMBER_OF_INTEGRATIONS": len(self._frames),
                "PARTIAL_NUMBER_OF_INTEGRATIONS": 0,
            },
        )
        _set_row_values(
            document,
            _OBSERVATION_PARAMETERS_PATH,
            {"UTC": started, "INTEGRATION_TIME": self._integration_time(started, ended)},
        )
        _set_row_values(
            document,
            _CONTROLLER_CONFIGURATION_PATH,
            {
                "ACQUISITION_SOFTWARE_NAME": "uirapuru_telescope",
                "ACQUISITION_SOFTWARE_VERSION": _distribution_version("uirapuru-record"),
            },
        )
        _append_rows(document, _SOFTWARE_VERSIONS_PATH, _software_rows())
        sdhdf_factory.write_sdhdf(document, self._output)

    def _integration_time(self, started: str, ended: str) -> float:
        """Measured integration time in seconds: the cadence of the session.

        The frames carry the SPEAD heap clock, but this design's tick scale is
        unresolved -- the ticks advance ~12.5e6 per second while ``ts_scale``
        says 32768 -- so they cannot be trusted for the cadence. The wall clock
        can: ``UTC_END - UTC_START`` over the number of frames is the cadence the
        board delivered, and it converges as the session gets longer. The
        frames' own spacing is used only when the session is too short for that,
        and a disagreement between the two is reported instead of swallowed.
        """
        stamps = np.asarray([stamp for _acc, stamp, _spectrum in self._frames], dtype="f8")
        spacing = float(np.median(np.diff(np.sort(stamps)))) if stamps.size > 1 else 0.0
        elapsed = (_parse_dt(ended) - _parse_dt(started)).total_seconds()
        if not stamps.size or elapsed <= 1.0:
            return spacing
        measured = elapsed / stamps.size
        if spacing and self._log is not None:
            drift = abs(measured - spacing) / max(measured, spacing)
            if drift > 0.2:
                message = (
                    f"the frames' own spacing ({spacing:.3f} s) disagrees with the "
                    f"session clock ({measured:.3f} s): the SPEAD timestamp scale "
                    "is not resolved, the wall clock is used"
                )
                self._log.warning(message)
        return measured

    def _frequency_axis(self) -> np.ndarray:
        """The band's channel grid in MHz, symmetric about the band centre.

        The spectrum is an FFT grid whose centre is the DDC's local oscillator,
        so the channel centres are symmetric about ``CENTRE_FREQUENCY`` with a
        spacing of ``CHANNEL_WIDTH`` (declared in kHz by the schema) over
        ``NUMBER_OF_CHANNELS`` channels. A channel count that disagrees with
        ``nchannels`` is a contract violation worth shouting about: the band's
        flags/weights are sized by the metadata, the data by this object.
        """
        band = self._metadata.get("band") if self._metadata else None
        band = band if isinstance(band, dict) else {}
        centre = _as_float(band.get("CENTRE_FREQUENCY")) or _DEFAULT_BAND_MHZ[0]
        declared = _as_float(band.get("NUMBER_OF_CHANNELS"))
        if declared and int(declared) != self._nchannels and self._log is not None:
            message = (
                f"observation metadata declares {int(declared)} channels but the "
                f"receiver writes {self._nchannels}: the band's flags/weights "
                "and the frequency axis will disagree"
            )
            self._log.warning(message)
        width = _as_float(band.get("CHANNEL_WIDTH")) * self._nchannels / 1000.0
        if not width:
            low = _as_float(band.get("LOW_FREQUENCY"))
            high = _as_float(band.get("HIGH_FREQUENCY"))
            width = high - low if high > low else 0.0
        step = (width or _DEFAULT_BAND_MHZ[1]) / self._nchannels
        offsets = np.arange(self._nchannels, dtype="f8") - (self._nchannels - 1) / 2.0
        return (centre + offsets * step).astype("<f4")

    def _finalize(self, valid: bool) -> SinkResult:
        """Register the run, never letting a catalog failure undo the file."""
        registered, run_id, error = False, None, None
        try:
            registered, run_id = self._register(self._start or _now_utc(), _now_utc())
        except Exception as exc:  # the file is written: don't lose it over the catalog
            error = f"{type(exc).__name__}: {exc}"
            if self._log is not None:
                msg = f"catalog registration failed for {self._output.name}: {error}"
                self._log.error(msg)
        return SinkResult(
            frames=len(self._frames),
            valid=valid,
            registered=registered,
            run_id=run_id,
            registration_error=error,
        )

    def _ensure_file(self) -> None:
        if self._initialized:
            return
        metadata = self._load_metadata()
        observation = metadata.setdefault("observation", {})
        start = observation.get("UTC_START")
        if not isinstance(start, str) or start in ("", "None"):
            start = _now_utc()
        observation["UTC_START"] = start
        self._start = start
        if self._calibration and self._output.is_file():
            # the session file already exists (created by the sky pass): the
            # calibration pass only appends its calibrator data to it
            self._initialized = True
            return
        observation["CALIBRATION_MODE"] = "ON" if self._calibration else "OFF"
        sdhdf_factory.init_observation(
            self._output,
            metadata=metadata,
            beams=self._beams,
            bands=self._bands,
            compression=self._compression,
        )
        self._initialized = True

    def _load_metadata(self) -> dict[str, object]:
        """The observation metadata, read once and kept for the band's grid."""
        if self._metadata is None:
            data = json.loads(self._metadata_path.read_text())
            if not isinstance(data, dict):
                raise ValueError(
                    f"{self._metadata_path}: observation metadata must be a JSON object"
                )
            self._metadata = data
        return self._metadata

    def _write_waterfall_into(self, document) -> None:
        n = len(self._frames)
        pol, bins = 1, 1
        waterfall = np.zeros((n, pol, self._nchannels, bins), dtype="<f4")
        for index, (_acc, _ts, spectrum) in enumerate(self._frames):
            waterfall[index, 0, :, 0] = spectrum[: self._nchannels]

        data_node = document.find(self._data_path)
        data_node.data = waterfall
        data_node.shape = tuple(waterfall.shape)

        freq_node = document.find(self._freq_path)
        freq_arr = self._frequency_axis().reshape(1, self._nchannels)
        freq_node.data = freq_arr
        freq_node.shape = tuple(freq_arr.shape)

    def _register(self, start: str, end: str) -> tuple[bool, int | None]:
        if self._registrar is None:
            return False, None
        run_name = self._output.stem
        # one session == one SDHDF file: a calibration pass appends to the file
        # the sky pass registered, so the run is re-opened and re-closed with
        # ``force`` — explicitly, and the products merge instead of duplicating.
        force = self._calibration
        started, ended = _parse_dt(start), _parse_dt(end)
        self._registrar.start_run(
            name=run_name,
            utc_start=started,
            observer=self._observer,
            session_name=run_name,
            calibration_mode=self._calibration_mode,
            force=force,
        )
        self._registrar.start_pass(
            run_name=run_name,
            kind=_pass_kind(self._calibration_mode),
            utc_start=started,
            n_channels=self._nchannels,
            source=self._source,
            stream_transport=self._stream_transport,
            description=(
                f"{self._calibration_mode} pass: {len(self._frames)} frames, "
                f"{self._chunks} chunk(s)"
            ),
            force=force,
        )
        product = sdhdf_product_draft(
            self._output,
            sdhdf_class="calibrator_data" if self._calibration else "astronomy_data",
            host=socket.gethostname(),
        )
        run = self._registrar.finish_run(
            name=run_name,
            utc_end=ended,
            products=[product],
            calibration_mode=self._calibration_mode,
            force=force,
        )
        return True, run.id
