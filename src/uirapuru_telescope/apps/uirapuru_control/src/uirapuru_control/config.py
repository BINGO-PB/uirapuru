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
    #: Seconds the orchestrator may take to finish after SIGTERM (passed to it
    #: as ``--stop-grace``; the orchestrator's own default is 120 s). It has to
    #: stay UNDER ``stop_timeout_s`` -- the control's patience -- and it is what
    #: bounds the recorder's ``close``, which rewrites the whole SDHDF twice
    #: (~20 s/GB measured on these disks). A 4k file of 24 h is ~5.7 GB, whose
    #: close runs at ~113 s: the 120 s default has no margin there, which is why
    #: this is settable instead of baked into the orchestrator.
    orchestrator_stop_grace_s: float = 120.0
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


class SkarabFieldConfig(_FrozenModel):
    """How the control plane reaches the **SKARAB field contract**.

    The field operations (acquire/stop/stats) are the ones documented by
    ``pipelines/python/uirapuru_decimation8_1k.py``: a payload on input, one
    JSON object on stdout, the log on stderr and the exit codes ``0`` (ok),
    ``1`` (execution failure) and ``2`` (invalid payload).

    This section names the script and the interpreter that has ``casperfpga``
    (Python 2.7 in the field); *where* it runs is
    :class:`LauncherConfig`'s job -- ``kind = "local"`` runs it here,
    ``kind = "ssh"`` runs it on the machine that is on the 40GbE network.
    """

    #: path of the field script, on the machine that runs it; empty means the
    #: control plane has no way to reach the board and only ``--simulate`` works
    script: str = ""
    #: interpreter with ``casperfpga``/``progska`` installed (Python 2.7)
    python: str = ""
    #: payload (device profile YAML) handed to ``--payload``; when empty the
    #: profile is looked up as ``<launcher.profile_dir>/<profile>.config.yaml``
    payload: str = ""
    #: how long one field operation may take before it is aborted
    timeout_s: float = Field(default=300.0, gt=0.0)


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
    skarab: SkarabFieldConfig = Field(default_factory=SkarabFieldConfig)
