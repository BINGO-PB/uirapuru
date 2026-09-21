"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/factory.py

Composition root (Fase 6): wires the real adapters behind the ports used by
the scheduler, according to the resolved :class:`Settings` -- a local
subprocess launcher (``uirapuru_orchestrator`` on the same machine) or a
remote SSH launcher (orchestrator on the LAN acquisition machine), the
AF_UNIX telemetry source, the HTTP metrics/monitor server and the SKARAB
controller: the field one (the py2.7 script that talks to the board) or the
loopback one when the run is simulated.

:func:`build_control_stack` returns a :class:`ControlStack` shared by the
CLI ``run`` command and by the integration/E2E tests, so the wiring is
defined once. Following the engine's convention, the composition root lives
at the package top level (``bingo_sdhdf.factory``), not inside
``application/`` (which depends only on ports).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

from uirapuru_control.adapters.daemon import write_pid_file
from uirapuru_control.adapters.field_skarab_controller import FieldSkarabController
from uirapuru_control.adapters.http_metrics import HttpMetricsServer
from uirapuru_control.adapters.json_state import JsonStateStore
from uirapuru_control.adapters.local_launcher import OrchestratorLocalLauncher
from uirapuru_control.adapters.logger import build_logger
from uirapuru_control.adapters.simulated_controller import SimulatedSkarabController
from uirapuru_control.adapters.ssh_launcher import SshLauncher
from uirapuru_control.adapters.system_clock import SystemClock
from uirapuru_control.adapters.unix_telemetry import UnixTelemetrySource
from uirapuru_control.application.metrics import MetricsStore
from uirapuru_control.application.scheduler import Scheduler
from uirapuru_control.config import Settings
from uirapuru_control.ports.controller import SkarabControllerPort
from uirapuru_control.ports.launcher import ProcessLauncherPort


@dataclass
class ControlStack:
    """Everything the CLI/E2E needs to run and observe one session."""

    scheduler: Scheduler
    metrics: MetricsStore
    metrics_server: HttpMetricsServer
    state_store: JsonStateStore
    log: logging.Logger

    def write_pid(self, pid_file: str) -> None:
        """Record this process' PID (Fase 7 daemon/supervision)."""
        write_pid_file(pid_file)

    def shutdown(self) -> None:
        """Ordered shutdown: stop the metrics server last."""
        self.metrics_server.stop()


def build_skarab_controller(settings: Settings, *, simulate: bool = True) -> SkarabControllerPort:
    """Select the SKARAB controller: the field one, or the loopback one.

        ``simulate`` is what ``uirapuru_control run --simulate`` (the default) and
    the E2E tests use: the board is never contacted. Otherwise the controller
    drives the field contract -- the py2.7 script named by ``[skarab]``, run here
    or on the acquisition machine per ``[launcher]`` -- which is the same code
    path ``make pipeline_run`` uses in the field.
    """
    if simulate:
        return SimulatedSkarabController()
    return FieldSkarabController(settings.skarab, settings.launcher)


def build_control_stack(
    settings: Settings,
    *,
    db_url: str | None = None,
    simulate: bool = True,
) -> ControlStack:
    """Wire real adapters from ``settings`` into a scheduler + monitor.

    ``db_url`` is forwarded to the acquisition process so the data server
    registers the observation/product in the catalog on close; ``simulate``
    runs the orchestrator in loopback (``uirapuru_acquire --simulate``, no
    hardware) and keeps the controller from contacting the board.
    """
    launcher_cfg = settings.launcher
    clock = SystemClock()
    metrics = MetricsStore(clock, window_s=60.0)
    metrics_server = HttpMetricsServer(metrics, settings.metrics.host, settings.metrics.port)
    telemetry = UnixTelemetrySource(settings.telemetry.socket_path)
    controller = build_skarab_controller(settings, simulate=simulate)
    state_store = JsonStateStore(settings.control.state_path)
    log = build_logger("uirapuru_control", log_dir=settings.control.log_dir)

    # The board is driven by the *field* interpreter, the one the plan names in
    # `[skarab] python` (the py2.7 venv with casperfpga and progska). The
    # launcher's own default is only a fallback for a plan that does not name
    # one: with the wrong interpreter the control child dies with
    # `ModuleNotFoundError: No module named 'casperfpga'` and the session records
    # nothing but a board that happened to be already running. A simulated run
    # drives the fake controller -- Python 3 code -- so it keeps the default.
    acquire_python = None
    if not simulate:
        acquire_python = settings.skarab.python or launcher_cfg.acquire_python

    if launcher_cfg.kind == "ssh":
        launcher: ProcessLauncherPort = SshLauncher(
            host=launcher_cfg.host,
            user=launcher_cfg.user,
            identity_file=launcher_cfg.identity_file,
            remote_repo=launcher_cfg.remote_repo,
            remote_python=launcher_cfg.record_python,
            acquire_python=acquire_python,
            record_python=launcher_cfg.record_python,
            connect_timeout_s=launcher_cfg.connect_timeout_s,
            simulate=simulate,
        )
    else:
        # local: run the orchestrator with the same interpreter as this app so
        # the subprocesses resolve the installed bingo_sdhdf/uirapuru deps; the
        # board side of the chain still gets the field interpreter
        launcher = OrchestratorLocalLauncher(
            python=sys.executable,
            acquire_python=acquire_python,
            db_url=db_url,
            simulate=simulate,
            logger=log,
        )

    scheduler = Scheduler(
        controller=controller,
        launcher=launcher,
        telemetry=telemetry,
        clock=clock,
        poll_interval_s=settings.scheduler.poll_interval_s,
        stop_timeout_s=settings.scheduler.stop_timeout_s,
        metrics=metrics,
        state_store=state_store,
        max_restarts=settings.scheduler.max_restarts,
        restart_backoff_s=settings.scheduler.restart_backoff_s,
        log=log,
    )
    return ControlStack(
        scheduler=scheduler,
        metrics=metrics,
        metrics_server=metrics_server,
        state_store=state_store,
        log=log,
    )
