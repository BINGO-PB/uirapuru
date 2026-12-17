"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/domain/plan.py

Unified observation plan parsed from ``observation.toml``.

``observation.toml`` is the **single source of truth** of the whole chain: it
carries the session, the acquisition decisions of this run, the control-plane
runtime (``control``/``scheduler``/``launcher``/``metrics``/``telemetry``), the
observation series and the SDHDF metadata that cannot be derived.

It deliberately says nothing about the *hardware*: the board IPs, the FPG path,
the register values, the ADC setup and the capture blocks live in the **device
profile YAML** on the acquisition machine, which this plan references through
``[acquisition] device_profile`` and never repeats.

``load_observation_plan`` parses the TOML into validated Pydantic models,
:meth:`ObservationPlan.settings` builds the control-plane settings and
``build_observation_requests`` maps each observation onto the existing
control-domain :class:`ObservationRequest`.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import tomllib
from pydantic import BaseModel, ConfigDict, Field

from uirapuru_control.config import (
    ControlConfig,
    LauncherConfig,
    MetricsConfig,
    SchedulerConfig,
    Settings,
    SkarabFieldConfig,
    TelemetryConfig,
)
from uirapuru_control.domain.models import ObservationRequest, SkarabConfig


class _FrozenModel(BaseModel):
    """Base for plan models: immutable and strict about unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Session(_FrozenModel):
    """Identity of an observing session: one SDHDF file for all observations."""

    name: str = "session"
    output_dir: str = ""


class Acquisition(_FrozenModel):
    """How this run drives the board -- the decisions the plan owns.

    The hardware itself (board IPs, FPG path, register values, ADC setup,
    capture blocks) is **not** described here: it lives in the device profile
    YAML on the acquisition machine, which this plan references and never
    repeats. The two facts below that the profile does leave open are the SPEAD
    destination: the profile ships ``spead.registers`` as ``null`` slots and the
    run fills them from here.
    """

    #: name of the hardware profile YAML on the acquisition machine
    #: (``<device_profile>.config.yaml``, next to the field pipeline)
    device_profile: str = "uirapuru_decimation8_1k"
    #: name of the board in the catalog inventory (``backend.name``) and in the
    #: metadata/logs of the run
    device: str = "skarab_01"
    #: where the data comes from: the board emitting the INAF SPEAD stream, or
    #: the controller polling its BRAM registers
    source: Literal["bram", "spead"] = "spead"
    #: transport between the receiver and the recording client
    stream_transport: Literal["udp", "unix"] = "udp"
    #: unix socket path when ``stream_transport = "unix"``
    unix_socket: str = ""
    #: machine running ``uirapuru-acquire`` -- written into the profile's
    #: ``spead.registers.dest_ip`` slot at run time
    spead_host: str = "127.0.0.1"
    #: port the receiver binds -- written into ``spead.registers.dest_port``
    spead_port: int = Field(default=9999, ge=0, le=65535)
    #: False drives the design already loaded on the board (``fpg.upload``)
    upload_fpg: bool = True
    #: Which products of the payload item ``0x1800`` are recorded, in the order
    #: they land on the product axis of the SDHDF ``data`` array. The design
    #: carries **four products per channel** (``xx``, ``yy``, ``re_xy``,
    #: ``im_xy``) and the default records all of them; ``("flat",)`` is the
    #: diagnostic wire order -- the words as they arrive, which mixes the four
    #: products into the channel axis -- and cannot be combined with names.
    #: What each product means is hardware: in the first_run setup ``xx`` is the
    #: polarisation and ``yy`` is a 50 ohm load
    payload_products: tuple[Literal["flat", "xx", "yy", "re_xy", "im_xy"], ...] = (
        "xx",
        "yy",
        "re_xy",
        "im_xy",
    )


class Mezzanine(_FrozenModel):
    """Spectrometer mezzanine settings of one observation."""

    decimation: int = Field(default=8, ge=1)
    #: requested integration time in seconds. The cadence itself is hardware
    #: (``acc_len`` x ``n_fft`` / FFT clock in the profile); this is the value
    #: the observation *asks* for, recorded in the metadata. Sub-second
    #: integrations (0.5 s) are allowed, so it is a float.
    integration: float = Field(default=1.0, gt=0.0)
    n_fft: int = Field(default=4096, ge=1)


class Channel(_FrozenModel):
    """One frequency channel band of an observation."""

    id: str = ""
    centre_frequency_mhz: float | None = Field(default=None, ge=0.0)
    bandwidth_mhz: float | None = Field(default=None, ge=0.0)


class Record(_FrozenModel):
    """How the recorder persists the waterfall -- the flush cadence.

    A dump (a *flush*) is what makes the integrations already received visible
    in the SDHDF file, so the operator can watch a long session grow. The
    streaming recorder appends only the new rows, so a dump is cheap and this
    cadence can be small without the O(N^2) cost of the old whole-file rewrite.
    """

    #: seconds between dumps; ``None`` disables the time trigger
    flush_seconds: float | None = Field(default=300.0, gt=0.0)
    #: frames between dumps; ``None`` disables the count trigger
    flush_interval: int | None = Field(default=None, ge=1)


class Observation(_FrozenModel):
    """One item of the observing series."""

    id: str
    name: str = ""
    #: which load the observation looks at: ``sky`` feeds ``astronomy_data``,
    #: ``hot``/``warm``/``cold`` feed ``calibrator_data``
    mode: Literal["sky", "hot", "warm", "cold"] = "sky"
    start_date: datetime | None = None
    duration_s: float = Field(default=0.0, ge=0.0)
    end_date: datetime | None = None
    description: str = ""
    mezzanine: Mezzanine = Field(default_factory=Mezzanine)
    channels: tuple[Channel, ...] = ()


class ObservationPlan(_FrozenModel):
    """A full observing session parsed from ``observation.toml``.

    The control-plane settings live in the same file as the session, so the
    operator edits one artifact: :meth:`settings` hands them to the control
    application. The hardware is reached only through
    ``acquisition.device_profile``.
    """

    version: str = "1.0"
    session: Session = Field(default_factory=Session)
    acquisition: Acquisition = Field(default_factory=Acquisition)
    control: ControlConfig = Field(default_factory=ControlConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    record: Record = Field(default_factory=Record)
    launcher: LauncherConfig = Field(default_factory=LauncherConfig)
    metrics: MetricsConfig = Field(default_factory=MetricsConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    skarab: SkarabFieldConfig = Field(default_factory=SkarabFieldConfig)
    observations: tuple[Observation, ...] = ()
    #: SDHDF metadata groups that are *not* derivable from the observations
    #: (project, observer, telescope, receiver description, ...)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def settings(self) -> Settings:
        """Build the control-plane settings carried by this plan."""
        return Settings(
            control=self.control,
            scheduler=self.scheduler,
            launcher=self.launcher,
            metrics=self.metrics,
            telemetry=self.telemetry,
            skarab=self.skarab,
        )


#: sections of an ``observation.toml`` (one file, one parse, both consumers)
_PLAN_SECTIONS = (
    "version",
    "session",
    "acquisition",
    "control",
    "scheduler",
    "record",
    "launcher",
    "metrics",
    "telemetry",
    "skarab",
    "observations",
    "metadata",
)

#: sections that were removed from the plan, kept only to fail with guidance
_REMOVED_SECTIONS: dict[str, str] = {
    "hosts": (
        "[hosts.*] was removed from observation.toml: use [launcher] "
        "(kind/host/user) for where the SKARAB software runs and "
        "[metrics]/[telemetry] for the monitor"
    ),
    "devices": (
        "[devices.*] was removed from observation.toml: the hardware (board "
        "IPs, FPG, registers, ADC, capture) lives in the device profile YAML "
        "referenced by [acquisition] device_profile"
    ),
}


def load_observation_plan(path: Path) -> ObservationPlan:
    """Parse an ``observation.toml`` file into a validated plan."""
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    return parse_observation_plan(raw)


def parse_observation_plan(raw: Mapping[str, Any]) -> ObservationPlan:
    """Validate a parsed TOML dict into an :class:`ObservationPlan`.

    The plan is self-contained: ``[session]``, ``[acquisition]``, the
    control-plane runtime sections, ``[[observations]]`` and ``[metadata.*]``.
    Sections that were moved out are rejected with the replacement to use.
    """
    removed = sorted(set(raw) & set(_REMOVED_SECTIONS))
    if removed:
        raise ValueError("; ".join(_REMOVED_SECTIONS[key] for key in removed))
    unknown = sorted(set(raw) - set(_PLAN_SECTIONS))
    if unknown:
        raise ValueError(f"unknown observation plan keys: {', '.join(unknown)}")
    data: dict[str, Any] = {
        "version": raw.get("version", "1.0"),
        "session": raw.get("session", {}),
        "acquisition": raw.get("acquisition", {}),
        "control": raw.get("control", {}),
        "scheduler": raw.get("scheduler", {}),
        "record": raw.get("record", {}),
        "launcher": raw.get("launcher", {}),
        "metrics": raw.get("metrics", {}),
        "telemetry": raw.get("telemetry", {}),
        "skarab": raw.get("skarab", {}),
        "observations": raw.get("observations", []),
        "metadata": raw.get("metadata", {}),
    }
    plan: ObservationPlan = ObservationPlan.model_validate(data)
    return plan


def build_observation_requests(plan: ObservationPlan) -> list[ObservationRequest]:
    """Map every observation in the plan onto a control-domain request.

    The hardware is **not** resolved here: ``request.skarab`` carries only the
    device-profile name, and the profile YAML on the acquisition machine fills
    the FPG and the registers when the run is launched.

    The channel count *is* resolved here: ``mezzanine.n_fft`` is the length of
    the design's FFT, i.e. the number of channels one dump carries, and it has
    to reach the receiver and the recorder as ``nchannels`` (they zero-pad to
    it and size the SDHDF ``data`` axis by it). A design of 1024 channels
    (``uirapuru_decimation8_1k``) runs the chain at 1024 and the 4k design at
    4096, from the same plan field.
    """
    requests: list[ObservationRequest] = []
    acquisition = plan.acquisition
    for obs in plan.observations:
        channels = [channel.model_dump(mode="json", exclude_none=True) for channel in obs.channels]
        context: dict[str, Any] = {
            "session": {"version": plan.version, "device": acquisition.device},
            "acquisition": acquisition.model_dump(mode="json", exclude_none=True),
            "mezzanine": obs.mezzanine.model_dump(mode="json"),
            "channels": channels,
            "description": obs.description,
        }
        # a plan carrying SDHDF metadata groups is the metadata source; without
        # it the session context is carried over (informational only)
        metadata = dict(plan.metadata) if plan.metadata else context
        request = ObservationRequest(
            name=obs.name or f"obs-{obs.id}",
            utc_start=obs.start_date,
            duration_s=obs.duration_s,
            # the design's FFT length is the channel count of one dump: it
            # travels to the receiver and the recorder as ``nchannels``
            nchannels=obs.mezzanine.n_fft,
            mode=acquisition.source,
            spead_host=acquisition.spead_host,
            spead_port=acquisition.spead_port,
            upload_fpg=acquisition.upload_fpg,
            payload_products=tuple(acquisition.payload_products),
            transport=acquisition.stream_transport,
            unix_socket=acquisition.unix_socket,
            # the supervision policy travels with the run: the grace the
            # orchestrator gets is what bounds the recorder's close
            stop_grace_s=plan.scheduler.orchestrator_stop_grace_s,
            flush_interval=plan.record.flush_interval,
            flush_seconds=plan.record.flush_seconds,
            calibration_mode=obs.mode,
            # the catalog names the board after the ``backend`` inventory row,
            # which is what ``[acquisition] device`` identifies
            backend=acquisition.device,
            skarab=SkarabConfig(profile=acquisition.device_profile, upload=acquisition.upload_fpg),
            metadata=metadata,
        )
        requests.append(request)
    return requests
