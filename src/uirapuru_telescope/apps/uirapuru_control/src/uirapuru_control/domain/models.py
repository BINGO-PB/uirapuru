"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/domain/models.py

Pydantic (frozen) domain models of the control plane: an observation
request, the resolved acquisition spec handed to the acquisition software,
and telemetry/metrics/result snapshots.

The request mirrors the observation template in
``refs/observation_metadata.json`` (free-form ``metadata``) plus the SKARAB
controller parameters (FPG bitstream and register writes) seen in
``Observations/Uirapuru_24h_31082026/uirapuru_decimation8_1k.py``.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from uirapuru_control.domain.states import ControlState


class _FrozenModel(BaseModel):
    """Base for domain models: immutable and strict about unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class SkarabConfig(_FrozenModel):
    """Which hardware profile drives the board, plus its resolved values.

    The *hardware* (board IPs, FPG path, register values) is owned by the
    device profile YAML on the acquisition machine and referenced by
    ``profile``. The ``fpg``/``registers`` fields are the *resolved* values
    read from that profile when a run is launched, so they stay empty until
    then.
    """

    profile: str = ""
    fpg: str = ""
    registers: dict[str, int] = Field(default_factory=dict)
    #: ``False`` drives the design already loaded on the board, which the field
    #: script spells ``--no-upload`` (``fpg.upload`` in the device profile)
    upload: bool = True


class ObservationRequest(_FrozenModel):
    """A requested observation (schedule + controller/SKARAB parameters)."""

    name: str
    utc_start: datetime | None = None
    duration_s: float = Field(default=0.0, ge=0.0)
    nchannels: int = Field(default=1024, ge=1)
    acc_len: int = Field(default=366210, ge=1)
    mode: Literal["bram", "spead"] = "spead"
    #: which load is observed: ``sky`` -> astronomy data, ``hot``/``warm``/
    #: ``cold`` -> calibrator data
    calibration_mode: Literal["sky", "hot", "warm", "cold"] = "sky"
    #: UDP port of the INAF SPEAD stream (``mode = "spead"``)
    spead_port: int = Field(default=9999, ge=0, le=65535)
    #: host the board must send the SPEAD stream to (the firmware's ``dest_ip``):
    #: the machine running ``uirapuru-acquire``
    spead_host: str = "127.0.0.1"
    #: False drives the design already loaded on the board (``fpg.upload``)
    upload_fpg: bool = True
    #: which products of the payload item ``0x1800`` are recorded, in the order
    #: they land on the product axis of the SDHDF ``data`` array: the board
    #: carries four products per channel (``xx``/``yy``/``re_xy``/``im_xy``)
    #: and ``("flat",)`` is the diagnostic wire order, which reproduces the
    #: words as they arrive instead of one product of every channel
    payload_products: tuple[str, ...] = ("xx", "yy", "re_xy", "im_xy")
    transport: Literal["udp", "unix"] = "udp"
    #: Unix datagram path the receiver forwards frames to when
    #: ``transport = "unix"`` (the recorder binds it). An empty path is not a
    #: «no socket»: it makes the receiver ``connect("")``, which the kernel
    #: rejects with ``EINVAL`` -- so it has to travel the whole way, from the
    #: plan's ``[acquisition] unix_socket`` to the children's argv.
    unix_socket: str = ""
    compression: str | None = None
    flush_interval: int | None = Field(default=None, ge=1)
    #: Seconds between dumps (the recorder's ``--flush-seconds``): what makes the
    #: integrations already received visible in the SDHDF file while it grows.
    #: ``None`` leaves the recorder's own default in charge.
    flush_seconds: float | None = Field(default=None, gt=0.0)
    #: Seconds the orchestrator may take to finish after SIGTERM before it is
    #: killed. It bounds the recorder's ``close``, which rewrites the whole
    #: SDHDF twice (~20 s/GB measured): a 4k file of 24 h is ~5.7 GB. ``None``
    #: leaves the orchestrator's own default in charge.
    stop_grace_s: float | None = Field(default=None, ge=1.0)
    #: catalog name of the board this observation drives (the plan's
    #: ``[acquisition] device``): the recording client links the run to that
    #: inventory row, so the file answers *which board* produced it
    backend: str = ""
    skarab: SkarabConfig = Field(default_factory=SkarabConfig)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AcquisitionState(str, Enum):
    """Runtime state of the acquisition-software process (from telemetry)."""

    STARTING = "starting"
    STREAMING = "streaming"
    FLUSHING = "flushing"
    STOPPED = "stopped"
    ERROR = "error"


class TelemetrySample(_FrozenModel):
    """One telemetry reading reported by the acquisition process."""

    utc: datetime
    state: AcquisitionState = AcquisitionState.STREAMING
    frames: int = Field(default=0, ge=0)
    dropped: int = Field(default=0, ge=0)
    link_ok: bool = True
    rate_hz: float | None = Field(default=None, ge=0.0)
    last_error: str | None = None


class MetricsSnapshot(_FrozenModel):
    """Accumulated control/metrics snapshot exposed by the Monitor."""

    state: ControlState = ControlState.IDLE
    observation: str | None = None
    updated_utc: datetime | None = None
    total_frames: int = Field(default=0, ge=0)
    total_dropped: int = Field(default=0, ge=0)
    rate_hz: float | None = Field(default=None, ge=0.0)
    last_error: str | None = None


class ObservationResult(_FrozenModel):
    """Outcome of one observation produced by the scheduler."""

    observation: str
    state: ControlState
    output_path: str | None = None
    frames: int = Field(default=0, ge=0)
    started_utc: datetime | None = None
    ended_utc: datetime | None = None
    message: str = ""


class SkarabOperationResult(_FrozenModel):
    """Outcome of one SKARAB field operation (acquire/stop/stats).

    Mirrors the result contract of the field script: ``ok`` is the exit status
    and ``status`` its own verdict, so a mismatch (a zero exit with a failed
    operation) stays visible instead of being flattened into a boolean.
    ``report`` carries the whole JSON object the script printed -- the board
    identity and links for ``stats``, the effective ADC/register/stream state
    for ``acquire`` -- so nothing the script reported is lost on the way here.
    """

    action: Literal["acquire", "stop", "stats"]
    ok: bool
    status: str = ""
    exit_code: int = 0
    error: str | None = None
    duration_s: float | None = None
    warnings: list[str] = Field(default_factory=list)
    report: dict[str, Any] = Field(default_factory=dict)

    @property
    def summary(self) -> str:
        """One line describing the operation, for logs and the CLI."""
        verdict = "ok" if self.ok else "fail"
        detail = self.error or self.status or "no detail"
        return f"{self.action}: {verdict} (exit {self.exit_code}) - {detail}"


class SystemSample(_FrozenModel):
    """Host system telemetry (disk/mem/cpu/traffic) for the dashboard.

    Produced by a local probe or pushed by a remote host (e.g. the SKARAB
    controller machine) over the monitor's ``tcp_listen`` channel.
    """

    host: str
    utc: datetime
    cpu_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    mem_used_bytes: int | None = Field(default=None, ge=0)
    mem_total_bytes: int | None = Field(default=None, ge=0)
    disk_used_bytes: int | None = Field(default=None, ge=0)
    disk_total_bytes: int | None = Field(default=None, ge=0)
    net_rx_bytes_s: float | None = Field(default=None, ge=0.0)
    net_tx_bytes_s: float | None = Field(default=None, ge=0.0)


class AcquisitionSpec(_FrozenModel):
    """Resolved payload handed to the acquisition software (record side).

    Produced from an :class:`ObservationRequest` by
    :func:`build_acquisition_spec`; the launcher (Fase 5) maps it to the
    ``uirapuru_record``/``uirapuru_orchestrator`` command line. JSON-safe via
    :meth:`to_payload` / :meth:`from_payload`.
    """

    observation: str
    output_path: str
    mode: Literal["bram", "spead"] = "spead"
    calibration_mode: Literal["sky", "hot", "warm", "cold"] = "sky"
    #: name of the device profile YAML on the acquisition machine: it holds the
    #: board IPs, the FPG path and the register values, and the plan never
    #: repeats them
    device_profile: str = ""
    #: where the profiles live on that machine (``launcher.profile_dir``)
    device_profile_dir: str = ""
    #: catalog name of the board (``backend.name``); empty means "do not link"
    backend: str = ""
    #: SPEAD destination: the host running the receiver and the port it binds
    spead_host: str = "127.0.0.1"
    spead_port: int = Field(default=9999, ge=0, le=65535)
    #: False drives the design already loaded on the board
    upload_fpg: bool = True
    #: which products of the payload item ``0x1800`` are recorded (``flat`` =
    #: the wire words as they arrive, one product per name given)
    payload_products: tuple[str, ...] = ("xx", "yy", "re_xy", "im_xy")
    transport: Literal["udp", "unix"] = "udp"
    unix_socket: str = ""
    nchannels: int = Field(default=1024, ge=1)
    duration_s: float = Field(default=0.0, ge=0.0)
    flush_interval: int | None = Field(default=None, ge=1)
    flush_seconds: float | None = Field(default=None, gt=0.0)
    stop_grace_s: float | None = Field(default=None, ge=1.0)
    compression: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        """Serialize to a JSON-safe dict (``mode="json"``)."""
        return self.model_dump(mode="json")

    @classmethod
    def from_payload(cls, data: Mapping[str, Any]) -> AcquisitionSpec:
        """Rebuild from the payload produced by :meth:`to_payload`."""
        spec: AcquisitionSpec = cls.model_validate(dict(data))
        return spec


def build_acquisition_spec(
    request: ObservationRequest,
    *,
    output_path: str,
    metadata: Mapping[str, Any] | None = None,
) -> AcquisitionSpec:
    """Resolve an :class:`AcquisitionSpec` from an observation request.

    ``metadata`` (when given) overrides the request's own ``metadata``;
    otherwise the request metadata is carried over unchanged.
    """
    return AcquisitionSpec(
        observation=request.name,
        output_path=output_path,
        mode=request.mode,
        calibration_mode=request.calibration_mode,
        device_profile=request.skarab.profile,
        backend=request.backend,
        spead_host=request.spead_host,
        spead_port=request.spead_port,
        upload_fpg=request.upload_fpg,
        payload_products=tuple(request.payload_products),
        transport=request.transport,
        unix_socket=request.unix_socket,
        nchannels=request.nchannels,
        duration_s=request.duration_s,
        flush_interval=request.flush_interval,
        flush_seconds=request.flush_seconds,
        stop_grace_s=request.stop_grace_s,
        compression=request.compression,
        metadata=dict(metadata) if metadata is not None else dict(request.metadata),
    )
