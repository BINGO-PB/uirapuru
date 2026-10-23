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

A recording that landed **no integration** is closed ``aborted``, not
``completed``: an empty file filed as a finished observation is a lie the
catalog keeps (§ :func:`_run_status`). And a recording whose file is already
recorded in the catalog is **refused** before anything is written: the file name
is deterministic, so a second session would overwrite the very file whose hash
the catalog froze. ``existing=EXISTING_APPEND`` adds to it, ``EXISTING_OVERWRITE``
starts over -- both deliberate, both named on the command line.

One frame is one integration, and it carries **every product** the receiver
forwarded: the payload item ``0x1800`` holds four per channel (``xx``, ``yy``,
``re_xy``, ``im_xy``). The products are written on dimension 1 of ``data`` —
the schema's ``PRODUCT_TYPE`` axis, the one
``band_parameters.NUMBER_OF_POLARISATIONS`` sizes — and named in the dataset's
own ``PRODUCT_TYPE`` attribute, because ``POLARISATION_TYPE`` (``|S4``) cannot
spell this correlator's product set (ADR-0012 §4-§5).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import importlib.metadata
import inspect
import json
import socket
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import h5py
import numpy as np
from bingo_sdhdf import factory as sdhdf_factory
from bingo_sdhdf.application.create import BandShape
from bingo_sdhdf.application.history import HistoryRecorder
from bingo_sdhdf.application.rows import coerce_value
from uirapuru_catalog.domain.enums import (
    PassKind,
    RunStatus,
    SourceKind,
    StreamTransport,
)

from uirapuru_record.adapters.catalog_registry import sdhdf_product_draft
from uirapuru_record.ports.registrar import RunRegistrarPort
from uirapuru_record.ports.sink import SinkResult

_UTC_FORMAT = "%Y-%m-%dT%H:%M:%S"

#: products carried by the payload item ``0x1800``, in wire order. This mirrors
#: ``uirapuru_acquire.receiver.payload.PRODUCTS`` the same way ``frame.py``
#: mirrors the receiver's codec: the recorder does not import the receiver, and
#: the names are what the session declares (``--payload-products``).
PAYLOAD_PRODUCTS: tuple[str, ...] = ("xx", "yy", "re_xy", "im_xy")

#: dataset attribute that names the product axis of a data array (schema:
#: "Product type, data array dimension 1")
_PRODUCT_TYPE_ATTRIBUTE = "PRODUCT_TYPE"

#: What the sink does when the output file is already there. ``refuse`` stops
#: before touching a file the catalog has already recorded and hashed -- the file
#: name is deterministic, so a second session would overwrite the very file the
#: catalog froze; ``overwrite`` (``--force``) starts a new session over it
#: deliberately; ``append`` keeps it and adds this pass to it.
EXISTING_REFUSE = "refuse"
EXISTING_OVERWRITE = "overwrite"
EXISTING_APPEND = "append"

#: observation modes that fill ``calibrator_data`` instead of ``astronomy_data``
_CALIBRATION_LOADS = ("hot", "warm", "cold")
#: the band the BINGO recording writes into (one beam, one band), and its two
#: data groups: ``astronomy_data`` (sky) and ``calibrator_data`` (hot/warm/cold)
_BAND = "beam_0/band_0"
_ASTRONOMY_DATA = "astronomy_data"
_CALIBRATOR_DATA = "calibrator_data"
_ASTRONOMY_DATA_PATH = "beam_0/band_0/astronomy_data/data"
_CALIBRATOR_DATA_PATH = "beam_0/band_0/calibrator_data/data"
_ASTRONOMY_FREQ_PATH = "beam_0/band_0/astronomy_data/frequency"
_CALIBRATOR_FREQ_PATH = "beam_0/band_0/calibrator_data/frequency"
_PRIMARY_HEADER_PATH = "metadata/primary_header"
_BAND_PARAMETERS_PATH = "beam_0/metadata/band_parameters"
_OBSERVATION_PARAMETERS_PATH = "beam_0/band_0/metadata/observation_parameters"
_CONTROLLER_CONFIGURATION_PATH = "configuration/controller_configuration"
_SOFTWARE_VERSIONS_PATH = "metadata/software_versions"

#: frame timestamps are UNIX seconds (the receiver rebuilds them from the SPEAD
#: immediates as ``sync_time + ticks/scale``).
#
#: The time axis they feed is encoded in **seconds since the file's
#: ``UTC_START``** (engine ADR-0011 §3): the acquisition cadence is sub-second,
#: and a ``float64`` MJD at ~6e4 days cannot keep adjacent integrations
#: distinct. A session file written by an engine that predates that revision
#: still carries MJD days (``UNIT = "d"``); the recorder follows the unit the
#: file declares, so it appends to either without mixing scales on one axis.
_UNIX_EPOCH_MJD = 40587.0
_SECONDS_PER_DAY = 86400.0
#: ``UNIT`` of a time axis counted in seconds from the origin.
_SECONDS_UNIT = "s"
#: values an SDHDF timestamp field carries when it holds no time at all.
_UNUSABLE_UTC = frozenset({"0", "none", "null"})
#: True when the installed engine can write the seconds scale
#: (``append_integrations(..., times_s=...)``, engine ADR-0011 §3). The file is
#: what decides the unit; this only says whether the engine can honour it.
_ENGINE_WRITES_SECONDS = (
    "times_s" in inspect.signature(sdhdf_factory.append_integrations).parameters
)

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


def _mark_calibration(path: str | Path, calibration: bool) -> None:
    """Flip ``primary_header.CALIBRATION_MODE`` in place (no rewrite).

    The first pass creates the file with the flag already set; a calibration
    pass appended to an existing file has to update the header row -- and a
    header row is metadata: it is stamped, not rewritten (engine ADR-0011).
    """
    sdhdf_factory.default_appender().set_table_field(
        path,
        table_path=_PRIMARY_HEADER_PATH,
        field="CALIBRATION_MODE",
        value="ON" if calibration else "OFF",
    )


def _mjd_of(unix_seconds: float) -> float:
    """Convert a frame timestamp (UNIX seconds) to MJD.

    Only for a session file whose axis still declares ``UNIT = "d"``; a file
    written by the current engine carries seconds from ``UTC_START`` (ADR-0011).
    """
    return _UNIX_EPOCH_MJD + float(unix_seconds) / _SECONDS_PER_DAY


def _unix_seconds_of(utc_text: str | None) -> float | None:
    """UNIX seconds of an SDHDF UTC timestamp, or ``None`` when unusable."""
    if not utc_text:
        return None
    text = utc_text.strip()
    if not text or text.lower() in _UNUSABLE_UTC:
        return None
    try:
        return _parse_dt(text).replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _attribute_default(attribute: object) -> str | None:
    """The ``default`` slot of an SDHDF triplet attribute, as text."""
    if attribute is None:
        return None
    try:
        raw = np.asarray(attribute)[0][2]
    except (IndexError, TypeError):
        return None
    text = raw.decode() if isinstance(raw, bytes) else str(raw)
    return text or None


def _text_of(raw: object) -> str | None:
    """An HDF5 fixed-width string cell as text (``None`` when empty)."""
    if isinstance(raw, bytes):
        return raw.decode(errors="replace")
    text = str(raw)
    return text or None


def _time_facts(path: Path) -> tuple[str | None, str | None]:
    """``(unit, UTC_START)`` the file itself declares for its time axis.

    Read from the two places that define the axis — the ``UNIT`` attribute of
    ``*/time`` and the ``primary_header`` row — so a session file written
    before the seconds scale is recognised instead of being appended to in the
    wrong unit, and a pass that adds to a session keeps the session's origin.
    """
    try:
        with h5py.File(path, "r") as handle:
            unit: str | None = None
            for group in (_ASTRONOMY_DATA, _CALIBRATOR_DATA):
                time_path = f"{_BAND}/{group}/time"
                if time_path in handle:
                    unit = _attribute_default(handle[time_path].attrs.get("UNIT")) or unit
            start: str | None = None
            if _PRIMARY_HEADER_PATH in handle:
                row = handle[_PRIMARY_HEADER_PATH][:1]
                if "UTC_START" in (row.dtype.names or ()):
                    start = _text_of(row["UTC_START"][0])
    except OSError:
        return None, None
    if _unix_seconds_of(start) is None:
        return unit, None
    return unit, start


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


def _run_status(frames: int) -> RunStatus:
    """How a session that landed ``frames`` integrations ended.

    The runbook's own success criterion is **frames > 0**, so an empty session
    is a run that did not observe: closing it ``ABORTED`` is what keeps a
    zero-frame recording from being filed as a completed observation, which is
    how two such runs entered the catalog on 2026-09-21.
    """
    return RunStatus.COMPLETED if frames > 0 else RunStatus.ABORTED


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
        products: Sequence[str] = PAYLOAD_PRODUCTS,
        existing: str = EXISTING_REFUSE,
        leave_open: bool = False,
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
        #: When the recording really began. The sink is built just before the
        #: receiver opens, so this is the observation's start -- while the first
        #: *flush* can be minutes later (``flush_seconds``). Stamping the start
        #: at the flush moved ``UTC_START``, the derived ``INTEGRATION_TIME``
        #: and the run's own dates by exactly that much: measured +302 s and
        #: +303 s on the two 30-minute takes of 2026-09-21, which made a 1 s
        #: integration read as 0,83 s in the product.
        self._started_utc = _now_utc()
        self._nchannels = nchannels
        self._beams = beams
        self._bands = bands
        self._products = tuple(products)
        self._existing = existing
        self._leave_open = leave_open
        self._registrar = registrar
        self._observer = observer
        self._source = source
        self._stream_transport = stream_transport
        self._calibration_mode = calibration_mode
        self._calibration = calibration_mode in _CALIBRATION_LOADS
        self._data_group = _CALIBRATOR_DATA if self._calibration else _ASTRONOMY_DATA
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
        #: unit of the file's time axis (``s`` for seconds from ``UTC_START``,
        #: ``d`` for the MJD days of a pre-revision session file) and the UNIX
        #: seconds that unit counts from -- both read from the file itself
        self._time_unit = _SECONDS_UNIT
        self._time_origin = 0.0
        self._metadata: dict[str, object] | None = None
        #: product axis of the file, learned from the first frame (the frames
        #: are what actually arrived; ``self._products`` is what was declared)
        self._nproducts: int | None = None
        self._count_warning = False
        self._mismatch_warning = False
        #: rows already in the file when this session adds to one (``--append``,
        #: or a calibration pass on a session file): they are kept, not replaced
        self._existing_rows = 0

    @property
    def _appending(self) -> bool:
        """True when the session asks to add to the file that is already there."""
        return self._existing == EXISTING_APPEND

    @property
    def _continuing(self) -> bool:
        """True when this sink adds to a session file that already exists."""
        return self._calibration or self._appending

    def add_frame(self, acc_n: int, timestamp: float, spectra: np.ndarray) -> None:
        """Accumulate one integration -- every product the frame carried.

        ``spectra`` is 2-D (``nproducts x nchannels``); a plain 1-D spectrum is
        read as a one-product frame, which is what the BRAM path and a
        single-product session send.
        """
        array = np.atleast_2d(np.asarray(spectra, dtype="<f4"))
        self._note_products(int(array.shape[0]))
        self._frames.append((acc_n, timestamp, array))
        if self._flush_due():
            self.flush()

    def _note_products(self, n_products: int) -> None:
        """Track the product axis of the file, warning once when it won't hold.

        The frames are the measurement: the file gets the product count they
        carry. Two disagreements are worth saying out loud, once each -- frames
        that contradict each other, and a declaration (the plan's
        ``payload_products``) that names a different number of products than the
        stream delivered, in which case the axis cannot be named.
        """
        if self._nproducts is None:
            self._nproducts = n_products
        elif n_products != self._nproducts:
            if not self._count_warning and self._log is not None:
                self._count_warning = True
                message = (
                    f"frames disagree on the product count ({n_products} against "
                    f"{self._nproducts}): the product axis keeps the first one"
                )
                self._log.warning(message)
            return
        declared = len(self._products)
        if n_products != declared and not self._mismatch_warning and self._log is not None:
            self._mismatch_warning = True
            message = (
                f"the stream carries {n_products} product(s) but the session "
                f"declares {declared} ({', '.join(self._products)}): the data "
                "array follows the stream and its PRODUCT_TYPE attribute is "
                "left unset"
            )
            self._log.warning(message)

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
        """Append the frames received since the last flush, plus a history line.

        Only the new frames are written: the waterfall, its time axis and its
        band grid grow *in place*, so a flush costs what it adds instead of
        rewriting the file recorded so far (engine ADR-0011). Measured on a
        70 MB session: ~660 ms to rewrite against ~1 ms to append one
        integration.
        """
        self._ensure_file()
        pending = self._frames[self._flushed_count :]
        if not pending:
            return
        self._chunks += 1
        sdhdf_factory.append_integrations(
            self._output,
            band=_BAND,
            payload=self._block(pending),
            **self._time_axis_values(pending),
            frequencies_mhz=np.tile(self._frequency_axis(), (len(pending), 1)),
            data_group=self._data_group,
        )
        if self._calibration:
            _mark_calibration(self._output, self._calibration)
        sdhdf_factory.record_history(
            self._output,
            process="uirapuru_record",
            description=self._history_description(),
            host=socket.gethostname(),
            date=_now_utc(),
        )
        self._flushed_count = len(self._frames)
        self._last_flush = time.monotonic()
        if self._log is not None:
            self._log.info("flushed chunk %d (%d frames)", self._chunks, len(self._frames))

    def _time_axis_values(
        self, frames: list[tuple[int, float, np.ndarray]]
    ) -> dict[str, list[float]]:
        """The time of ``frames``, in the unit the file's axis declares.

        Seconds since ``UTC_START`` for a file written by the current engine --
        the scale that keeps a sub-second cadence strictly increasing -- and MJD
        days for a session file that predates it, so an append never mixes two
        units on one axis.
        """
        if self._time_unit != _SECONDS_UNIT:
            return {"times_mjd": [_mjd_of(stamp) for _acc, stamp, _spectra in frames]}
        if not _ENGINE_WRITES_SECONDS:
            raise RuntimeError(
                f"{self._output}: the time axis counts seconds since UTC_START, but "
                f"the installed bingo-sdhdf {_distribution_version('bingo-sdhdf')} "
                "predates that scale: upgrade the engine to append to this file"
            )
        return {"times_s": [float(stamp) - self._time_origin for _acc, stamp, _spectra in frames]}

    def _block(self, frames: list[tuple[int, float, np.ndarray]]) -> np.ndarray:
        """The frames as one waterfall block ``(n, products, channels, 1)``.

        Dimension 1 is the product axis (the schema's ``PRODUCT_TYPE``), so a
        frame lands as ``block[i, :, :, 0]`` -- the same rule the whole-file
        write followed, applied to the new integrations only.
        """
        n_products = self._nproducts or len(self._products) or 1
        block = np.zeros((len(frames), n_products, self._nchannels, 1), dtype="<f4")
        for index, (_acc, _ts, spectra) in enumerate(frames):
            rows = min(spectra.shape[0], n_products)
            columns = min(spectra.shape[1], self._nchannels)
            block[index, :rows, :columns, 0] = spectra[:rows, :columns]
        return block

    def _history_description(self) -> str:
        """History line for a flush, naming the load when calibrating."""
        text = f"chunk {self._chunks}: {len(self._frames)} frames flushed"
        if self._existing_rows:
            text = f"{text} ({self._existing_rows} already in the file)"
        if self._calibration:
            return f"{text} (calibration load: {self._calibration_mode.upper()})"
        return text

    def close(self) -> SinkResult:
        if len(self._frames) > self._flushed_count or not self._initialized:
            self.flush()
        self._finalize_metadata()
        self._check_declared_products()
        report = sdhdf_factory.validate_sdhdf(self._output, version="bingo-1.0")
        if self._log is not None:
            self._log.info("SDHDF valid: %s (%d issues)", report.ok, len(report.errors))
        return self._finalize(report.ok)

    def _finalize_metadata(self) -> None:
        """Write the facts that only exist once the observation is over.

        ``UTC_END``, the lifecycle status, the integration counts, the measured
        integration time, the software identity and the ``software_versions``
        rows are all runtime facts: the engine fills the file from the
        observation metadata when it creates it, so they are written here --
        after the last flush -- in a single pass over the file.

        The pass is a read-modify-write on purpose: it runs **once per session**
        (a rewrite of the session file), while the per-flush path appends. The
        data's ``PRODUCT_TYPE`` attribute is named here too, for the same reason:
        an attribute is not something an append can carry.
        """
        if not self._output.is_file():
            return
        document = sdhdf_factory.read_sdhdf(self._output, lazy=False)
        started, ended = self._start or _now_utc(), _now_utc()
        _set_row_values(
            document,
            _PRIMARY_HEADER_PATH,
            {"UTC_END": ended, "OBSERVATION_STATUS": self._file_status()},
        )
        _set_row_values(
            document,
            _BAND_PARAMETERS_PATH,
            {
                "NUMBER_OF_INTEGRATIONS": self._total_rows(),
                "PARTIAL_NUMBER_OF_INTEGRATIONS": 0,
            },
        )
        _set_row_values(
            document,
            _OBSERVATION_PARAMETERS_PATH,
            {
                "UTC": started,
                "INTEGRATION_TIME": self._integration_time(started, ended),
            },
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
        data_node = document.find(self._data_path)
        if data_node is not None:
            self._name_products(data_node, self._nproducts or 1)
        HistoryRecorder(document).record_history(
            process="uirapuru_record",
            description=(
                f"session {self._file_status()}: {self._total_rows()} integration(s) "
                f"in {self._chunks} chunk(s), {self._calibration_mode} pass"
            ),
            host=socket.gethostname(),
            date=_now_utc(),
        )
        sdhdf_factory.write_sdhdf(document, self._output)

    def _file_status(self) -> str:
        """What the file says about its own lifecycle (engine ADR-0011).

        A part of a session that will go on (``--leave-open``) is ``open``; a
        recording that landed nothing is ``aborted`` -- the same rule the run's
        own status follows -- and anything else is ``closed``.
        """
        if self._leave_open:
            return "open"
        if not len(self._frames):
            return "aborted"
        return "closed"

    def _check_declared_products(self) -> None:
        """Compare the product axis actually written with the declared one.

        ``NUMBER_OF_POLARISATIONS`` sizes dimension 1 of ``data`` (the product
        axis) and every flag/weight array the engine templates from the schema,
        so a plan that declares a different number of products than the stream
        delivered leaves the file unable to describe itself. The count written
        is the one the frames carried; the declaration is reported, not
        overridden -- the same rule the channel count follows.
        """
        band = self._metadata.get("band") if self._metadata else None
        band = band if isinstance(band, dict) else {}
        declared = _as_float(band.get("NUMBER_OF_POLARISATIONS"))
        written = self._nproducts or 0
        if declared and written and int(declared) != written and self._log is not None:
            message = (
                f"observation metadata declares {int(declared)} product(s) but the "
                f"recorder wrote {written} on the product axis: flags, weights and "
                "the axis itself will disagree"
            )
            self._log.warning(message)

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
            # the template does not name one, so the session start is the moment
            # this sink was built -- not the moment the first flush happened
            start = self._started_utc
        elif _unix_seconds_of(start) is None:
            # the time axis counts from this instant, so an unreadable one would
            # leave the axis without an origin: the clock is the fact here
            if self._log is not None:
                message = (
                    f"observation metadata declares UTC_START={start!r}, which is not "
                    f"a timestamp: the session start ({self._started_utc}) is used, "
                    "because the time axis counts from it"
                )
                self._log.warning(message)
            start = self._started_utc
        observation["UTC_START"] = start
        self._start = start
        if self._output.is_file():
            self._guard_existing_file()
        if self._continuing and self._output.is_file():
            # the session file already exists: this pass only adds to it. An
            # explicit append keeps the integrations already written (a
            # calibration pass writes into its own dataset, which a fresh file
            # leaves empty), and the rows that are there stay
            self._existing_rows = self._rows_in_file() if self._appending else 0
            self._initialized = True
            self._adopt_time_axis(start)
            return
        observation["CALIBRATION_MODE"] = "ON" if self._calibration else "OFF"
        # the data dimensions this recording will produce, declared at creation:
        # the arrays are then born the right size and every append only grows the
        # time axis (engine ADR-0011). The band_parameters row still states what
        # the *metadata* declares -- a disagreement is reported, not overridden.
        sdhdf_factory.init_observation(
            self._output,
            metadata=metadata,
            beams=self._beams,
            bands=self._bands,
            compression=self._compression,
            band_shape=BandShape(
                channels=self._nchannels,
                polarisations=self._nproducts or len(self._products) or 1,
            ),
        )
        self._initialized = True
        self._adopt_time_axis(start)

    def _adopt_time_axis(self, fallback_start: str) -> None:
        """Adopt the origin and the unit the file's time axis already carries.

        The axis counts from the file's ``UTC_START``: a pass that adds to a
        session must not re-base it on whatever the metadata of *this* pass
        says, or the integrations written before and after would be measured
        from two different instants. The unit is the file's too -- a session
        file written before the seconds scale declares ``UNIT = "d"`` (MJD) --
        and the engine capability decides whether that unit can be written at
        all (see :meth:`_time_axis_values`).
        """
        unit, file_start = _time_facts(self._output)
        if file_start is not None and file_start != fallback_start:
            if self._log is not None:
                message = (
                    f"{self._output.name}: the session started at {file_start}, not "
                    f"at {fallback_start}: the time axis keeps counting from the "
                    "file's own UTC_START"
                )
                self._log.warning(message)
            self._start = file_start
        elif file_start is None:
            # no origin a reader could resolve: stamp one (metadata only, the
            # waterfall is not touched), so the axis stays self-describing
            sdhdf_factory.default_appender().set_table_field(
                self._output,
                table_path=_PRIMARY_HEADER_PATH,
                field="UTC_START",
                value=self._start,
            )
            if self._log is not None and self._continuing:
                message = (
                    f"{self._output.name} had no readable UTC_START: stamped "
                    f"{self._start} as the origin of its time axis"
                )
                self._log.warning(message)
        self._time_unit = unit or (_SECONDS_UNIT if _ENGINE_WRITES_SECONDS else "d")
        self._time_origin = _unix_seconds_of(self._start) or 0.0

    def _guard_existing_file(self) -> None:
        """Refuse to quietly overwrite a file the catalog already recorded.

        The SDHDF path is deterministic and the run name comes from it, so a
        second session would rewrite the file whose hash the catalog froze --
        and ``verify`` would then report a mismatch only the operator could
        explain. A file that is *not* a closed, recorded run (an interrupted
        session) is still fair game: that one is resumed, not overwritten.
        """
        recorded = self._recorded_run()
        if recorded is None or recorded.utc_end is None:
            return
        if self._continuing or self._existing == EXISTING_OVERWRITE:
            # adding to the file, or starting over deliberately: both were asked
            # for by name
            return
        digest = recorded.sdhdf_sha256 or "not recorded"
        message = (
            f"{self._output} is the file of the recorded run {recorded.name!r} "
            f"(sdhdf sha256 {digest}): overwriting it would break the catalog's "
            "evidence. Use --append to add this pass to it, --force to start a "
            "new session over it, or write to another name"
        )
        raise FileExistsError(message)

    def _recorded_run(self):
        """The catalog's row for the run this file belongs to, if any."""
        if self._registrar is None:
            return None
        return self._registrar.recorded_run(name=self._output.stem)

    def _rows_in_file(self) -> int:
        """Integrations a previous pass already wrote into the file.

        The data arrays of a fresh file carry the engine's template row (one row
        of zeros, whatever the band really is), so the shape of the dataset is
        not the answer: what a previous pass wrote is the count the writer
        itself maintains in ``band_parameters.NUMBER_OF_INTEGRATIONS``.
        """
        if not self._output.is_file():
            return 0
        document = sdhdf_factory.read_sdhdf(self._output, lazy=False)
        node = document.find(_BAND_PARAMETERS_PATH)
        if node is None:
            return 0
        rows = np.asarray(node.data)
        if rows.size == 0 or "NUMBER_OF_INTEGRATIONS" not in rows.dtype.names:
            return 0
        return max(0, int(rows["NUMBER_OF_INTEGRATIONS"][0]))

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

    def _total_rows(self) -> int:
        """Integrations in the file as this session leaves it."""
        return self._existing_rows + len(self._frames)

    def _name_products(self, data_node, n_products: int) -> None:
        """Name the product axis in the dataset's own ``PRODUCT_TYPE`` attribute.

        The schema declares the attribute ("Product type, data array dimension
        1") but has no table field that can spell ``xx,yy,re_xy,im_xy``:
        ``band_parameters.POLARISATION_TYPE`` is ``|S4``, a fixed-width string
        that can hold ``XXYY`` at best and cannot describe auto-correlations
        next to the two halves of a cross product. The attribute carries the
        names the session declared, and only when they count what the stream
        delivered -- otherwise the axis stays unnamed rather than mislabelled.
        """
        attribute = data_node.attributes.get(_PRODUCT_TYPE_ATTRIBUTE)
        if attribute is None or n_products != len(self._products):
            return
        attribute.value = ",".join(self._products)

    def _register(self, start: str, end: str) -> tuple[bool, int | None]:
        if self._registrar is None:
            return False, None
        run_name = self._output.stem
        # one session == one SDHDF file: a calibration pass -- or a session
        # explicitly added to an existing file -- appends to the file the first
        # pass registered, so the run is re-opened and re-closed with ``force``:
        # explicitly, and the products merge instead of duplicating.
        force = self._continuing or self._existing == EXISTING_OVERWRITE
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
            status=self._run_status(),
            calibration_mode=self._calibration_mode,
            force=force,
            leave_open=self._leave_open,
        )
        return True, run.id

    def _run_status(self) -> RunStatus:
        """The status this recording closes its run with.

        A recording that is *added to* an existing session never downgrades the
        run: the run's outcome is the session's, and an excursion that landed
        nothing is described by its own pass, not by flipping the session to
        aborted.
        """
        if self._continuing:
            return RunStatus.COMPLETED
        return _run_status(len(self._frames))
