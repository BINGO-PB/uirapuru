"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/config.py

Control-plane settings of the Uirapuru acquisition chain, validated with
Pydantic.

The settings are **not** loaded from a file of their own: they are the
``[control]``/``[scheduler]``/``[launcher]``/``[metrics]``/``[telemetry]``
sections of ``observation.toml`` -- the single source of truth of the chain --
parsed by :mod:`uirapuru_control.domain.plan` and handed over through
:meth:`uirapuru_control.domain.plan.ObservationPlan.settings`. This module owns
the models and their defaults.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _FrozenModel(BaseModel):
    """Base for configuration models: immutable and strict about unknown keys."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class ControlConfig(_FrozenModel):
    """Top-level control options (logging/state)."""

    log_dir: str = "/var/log/uirapuru"
    state_path: str = "/var/lib/uirapuru/control_state.json"
    pid_file: str = "/tmp/uirapuru_control.pid"
    verbose: bool = False


class SchedulerConfig(_FrozenModel):
    """Scheduler/state-machine timing and supervision policy."""

    poll_interval_s: float = 0.5
    stop_timeout_s: float = 30.0
    max_restarts: int = 3
    restart_backoff_s: float = 5.0


class LauncherConfig(_FrozenModel):
    """How the acquisition-software process is spawned (local or via SSH).

    ``kind`` answers "is the SKARAB machine this one or a remote host?":
    ``local`` runs the board software on the machine that runs the control
    plane, ``ssh`` spawns it on ``host`` as ``user``.
    """

    kind: Literal["local", "ssh"] = "local"
    host: str = ""
    user: str = ""
    identity_file: str = ""
    remote_repo: str = ""
    #: path of the SKARAB-side script on the machine that runs it
    controller_software: str = ""
    #: directory holding the device profile YAMLs on that machine
    #: (``<profile_dir>/<device_profile>.config.yaml``)
    profile_dir: str = ""
    #: true when that machine runs the controller inside a container
    docker: bool = False
    record_python: str = "python3"
    acquire_python: str = "python2.7"
    connect_timeout_s: float = 10.0


class MetricsConfig(_FrozenModel):
    """HTTP metrics/monitor endpoint (started together with the scheduler)."""

    host: str = "127.0.0.1"
    port: int = 9100


class TelemetryConfig(_FrozenModel):
    """Inbound telemetry channel from the acquisition process."""

    kind: Literal["unix", "udp"] = "unix"
    socket_path: str = "/tmp/uirapuru_control_telemetry.sock"
    host: str = "127.0.0.1"
    port: int = 9101


class Settings(_FrozenModel):
    """Resolved configuration of the whole uirapuru_control application.

    Built from the ``observation.toml`` sections by
    :meth:`ObservationPlan.settings`; the defaults here are what a plan that
    omits a section gets.
    """

    control: ControlConfig = Field(default_factory=ControlConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    launcher: LauncherConfig = Field(default_factory=LauncherConfig)
    metrics: MetricsConfig = Field(default_factory=MetricsConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
