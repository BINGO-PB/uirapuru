"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/adapters/sdhdf_writer.py

SDHDF sink: accumulates the received spectra and writes an SDHDF file (via
``bingo_sdhdf``) with the waterfall payload. The acquisition cycle is
**chunked** — every ``flush_interval`` frames the waterfall is persisted and a
``metadata/history`` line is appended recording the flush. On close the
remaining frames are flushed, ``UTC_END`` is auto-populated, and — when a
registry is provided — the observation and its product are registered in the
``bingo_sdhdf_files`` catalog.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import hashlib
import json
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from bingo_sdhdf import factory as sdhdf_factory
from bingo_sdhdf.application.history import HistoryRecorder
from bingo_sdhdf.application.rows import coerce_value
from bingo_sdhdf_files.ports.registry import (
    ObservationDraft,
    ObservationRegistryPort,
    ProductDraft,
)

_UTC_FORMAT = "%Y-%m-%dT%H:%M:%S"
_DEFAULT_PROJECT = "Uirapuru First Light"
_CHUNK = 1 << 20

#: observation modes that fill ``calibrator_data`` instead of ``astronomy_data``
_CALIBRATION_LOADS = ("hot", "warm", "cold")
_ASTRONOMY_DATA_PATH = "beam_0/band_0/astronomy_data/data"
_CALIBRATOR_DATA_PATH = "beam_0/band_0/calibrator_data/data"
_ASTRONOMY_FREQ_PATH = "beam_0/band_0/astronomy_data/frequency"
_CALIBRATOR_FREQ_PATH = "beam_0/band_0/calibrator_data/frequency"
_PRIMARY_HEADER_PATH = "metadata/primary_header"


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


@dataclass(frozen=True)
class SinkResult:
    """Outcome of finalizing a recorded observation."""

    frames: int
    valid: bool
    registered: bool = False
    observation_id: int | None = None


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime(_UTC_FORMAT)


def _parse_dt(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
        registry: ObservationRegistryPort | None = None,
        observer: str | None = None,
        calibration_mode: str = "sky",
        flush_interval: int | None = None,
        compression: str | None = None,
        log=None,
    ) -> None:
        self._output = Path(output_path)
        self._metadata_path = Path(metadata_path)
        self._nchannels = nchannels
        self._beams = beams
        self._bands = bands
        self._registry = registry
        self._observer = observer
        self._calibration_mode = calibration_mode
        self._calibration = calibration_mode in _CALIBRATION_LOADS
        self._data_path = _CALIBRATOR_DATA_PATH if self._calibration else _ASTRONOMY_DATA_PATH
        self._freq_path = _CALIBRATOR_FREQ_PATH if self._calibration else _ASTRONOMY_FREQ_PATH
        self._flush_interval = flush_interval
        self._compression = compression
        self._log = log
        self._frames: list[tuple[int, float, np.ndarray]] = []
        self._flushed_count = 0
        self._chunks = 0
        self._initialized = False
        self._start: str | None = None

    def add_frame(self, acc_n: int, timestamp: float, spectrum: np.ndarray) -> None:
        self._frames.append((acc_n, timestamp, np.asarray(spectrum, dtype="<f4")))
        if (
            self._flush_interval
            and (len(self._frames) - self._flushed_count) >= self._flush_interval
        ):
            self.flush()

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
        report = sdhdf_factory.validate_sdhdf(self._output, version="bingo-1.0")
        if self._log is not None:
            self._log.info("SDHDF valid: %s (%d issues)", report.ok, len(report.errors))
        registered, observation_id = self._register(self._start or _now_utc(), _now_utc())
        return SinkResult(
            frames=len(self._frames),
            valid=report.ok,
            registered=registered,
            observation_id=observation_id,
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
        data = json.loads(self._metadata_path.read_text())
        if not isinstance(data, dict):
            raise ValueError(f"{self._metadata_path}: observation metadata must be a JSON object")
        return data

    def _write_waterfall_into(self, document) -> None:
        n = len(self._frames)
        pol, bins = 1, 1
        waterfall = np.zeros((n, pol, self._nchannels, bins), dtype="<f4")
        for index, (_acc, _ts, spectrum) in enumerate(self._frames):
            waterfall[index, 0, :, 0] = spectrum[: self._nchannels]

        data_node = document.find(self._data_path)
        data_node.data = waterfall
        data_node.shape = tuple(waterfall.shape)

        freq_axis = np.linspace(980.0, 1260.0, self._nchannels, dtype="<f4")
        freq_node = document.find(self._freq_path)
        freq_arr = freq_axis.reshape(1, self._nchannels)
        freq_node.data = freq_arr
        freq_node.shape = tuple(freq_arr.shape)

    def _register(self, start: str, end: str) -> tuple[bool, int | None]:
        if self._registry is None:
            return False, None
        project_id = self._registry.ensure_project(name=_DEFAULT_PROJECT)
        name = self._output.stem
        # one session == one observation in the catalog: a calibration pass
        # appends to the file the sky pass registered, so it re-opens the
        # (already closed) session instead of being refused
        force = self._calibration
        self._registry.register_observation(
            ObservationDraft(
                name=name,
                project_id=project_id,
                observer=self._observer,
                date_start=_parse_dt(start),
            ),
            force=force,
        )
        product = ProductDraft(
            kind="sdhdf",
            name=self._output.name,
            path=str(self._output),
            sha256=_sha256(self._output),
            size_bytes=self._output.stat().st_size,
        )
        closed = self._registry.close_observation(
            name=name, utc_end=_parse_dt(end), products=[product], force=force
        )
        return True, closed.id
