"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/application/scheduler.py

The control scheduler: drives one observation through the Fase-2 state
machine, applying the ``skarab_control_flow.md`` lifecycle.

Flow per observation:
1. ``CONFIGURING`` — ask the SKARAB controller port to load the FPG and apply
   the register writes (``SkarabConfig``); on failure the run is ``ABORTED``
   and no acquisition is started.
2. ``CONFIGURED`` → ``ACQUIRING`` — spawn the acquisition software
   (``ProcessLauncherPort``) with the resolved ``AcquisitionSpec`` and open
   the telemetry channel.
3. While acquiring, poll telemetry (``TelemetrySourcePort``) and the process:
   a normal deadline (``duration_s``), a requested stop, a link loss / packet
   timeout (forced stop → ``ABORTED``), or a crash/telemetry error
   (→ ``ERROR``). Supervision (Fase 7): a non-zero AS exit is restarted with
   backoff up to ``max_restarts`` before escalating to ``ERROR``.
4. Every lifecycle transition is published to the metrics store and — when a
   :class:`StateStorePort` is injected — persisted, so ``status`` can report
   and safely recover an interrupted observation after a crash/restart.
5. Tear down in order: stop the process, close telemetry (``STOPPING``), then
   finish ``COMPLETED`` / ``ABORTED`` / ``ERROR``.

Depends only on ports and domain models — never on concrete adapters.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from uirapuru_control.domain.models import (
    AcquisitionSpec,
    AcquisitionState,
    ObservationRequest,
    ObservationResult,
)
from uirapuru_control.domain.states import ControlSession, ControlState, is_terminal
from uirapuru_control.ports.clock import ClockPort
from uirapuru_control.ports.controller import SkarabControllerPort
from uirapuru_control.ports.launcher import LaunchedProcess, ProcessLauncherPort
from uirapuru_control.ports.metrics import MetricsStorePort
from uirapuru_control.ports.state import StateStorePort
from uirapuru_control.ports.telemetry import TelemetrySourcePort


class SchedulerBusyError(RuntimeError):
    """Raised when an observation is requested while another is running."""


class Scheduler:
    """Owns the lifecycle of the acquisition and the SKARAB controller.

    Injected ports keep it I/O-free and deterministic under a fake clock;
    the composition root (Fase 5/6/7) wires real adapters.
    """

    def __init__(
        self,
        *,
        controller: SkarabControllerPort,
        launcher: ProcessLauncherPort,
        telemetry: TelemetrySourcePort,
        clock: ClockPort,
        poll_interval_s: float = 0.5,
        stop_timeout_s: float = 30.0,
        metrics: MetricsStorePort | None = None,
        state_store: StateStorePort | None = None,
        max_restarts: int = 0,
        restart_backoff_s: float = 5.0,
        log: logging.Logger | None = None,
    ) -> None:
        self._controller = controller
        self._launcher = launcher
        self._telemetry = telemetry
        self._clock = clock
        self._poll_interval_s = poll_interval_s
        self._stop_timeout_s = stop_timeout_s
        self._metrics = metrics
        self._state_store = state_store
        self._max_restarts = max_restarts
        self._restart_backoff_s = restart_backoff_s
        self._log = log
        self._session = ControlSession()
        self._current: str | None = None
        self._running = False
        self._stop_requested = False
        self._frames = 0
        self._last_error: str | None = None
        self._restarts = 0

    @property
    def state(self) -> ControlState:
        """Current control state of the scheduler session."""
        return self._session.state

    @property
    def running(self) -> bool:
        """Whether an observation is currently running."""
        return self._running

    @property
    def frames(self) -> int:
        """Total frames reported by telemetry during the current run."""
        return self._frames

    @property
    def restarts(self) -> int:
        """Acquisition restarts performed during the current run."""
        return self._restarts

    def request_stop(self) -> None:
        """Ask a running observation to stop after the current poll cycle.

        Safe to call repeatedly and when idle (no-op in that case).
        """
        self._stop_requested = True

    def reset(self) -> None:
        """Return a finished session to ``IDLE`` for the next observation."""
        self._session.reset()

    def run_observation(
        self, request: ObservationRequest, spec: AcquisitionSpec
    ) -> ObservationResult:
        """Run one observation end to end; return its result.

        Raises :class:`SchedulerBusyError` if another observation is already
        running. A terminal session is automatically reset before starting.
        """
        if self._running:
            raise SchedulerBusyError("an observation is already running")
        if is_terminal(self._session.state):
            self._session.reset()

        started = self._clock.now
        self._current = request.name
        self._running = True
        self._stop_requested = False
        self._frames = 0
        self._last_error = None
        self._restarts = 0
        if self._metrics is not None:
            self._metrics.reset()
        self._publish(ControlState.CONFIGURING)

        try:
            return self._run(request, spec, started)
        finally:
            self._running = False

    def _run(
        self, request: ObservationRequest, spec: AcquisitionSpec, started: datetime
    ) -> ObservationResult:
        # --- configure the SKARAB (fpg + registers) -------------------------
        self._session.transition(ControlState.CONFIGURING)
        configured = self._controller.configure(request.skarab)
        if not configured:
            self._session.transition(ControlState.ABORTED)
            message = "configuration failed (fpg/registers not applied)"
            return self._build_result(request, spec, started, ControlState.ABORTED, message)

        self._session.transition(ControlState.CONFIGURED)
        self._publish(ControlState.CONFIGURED)

        # --- spawn the acquisition software --------------------------------
        process: LaunchedProcess
        try:
            process = self._launcher.spawn(spec)
        except Exception as exc:  # pragma: no cover - defensive boundary
            self._session.transition(ControlState.IDLE)  # release configuration
            message = f"failed to start the acquisition software: {exc}"
            return self._build_result(request, spec, started, ControlState.ABORTED, message)

        self._session.transition(ControlState.ACQUIRING)
        self._publish(ControlState.ACQUIRING)

        deadline: datetime | None = None
        if request.duration_s and request.duration_s > 0:
            deadline = started + timedelta(seconds=request.duration_s)

        telemetry_opened = False
        fault_error: str | None = None
        forced = False
        try:
            try:
                self._telemetry.open()
                telemetry_opened = True
            except Exception as exc:  # pragma: no cover - defensive boundary
                fault_error = f"telemetry channel failed to open: {exc}"
            if fault_error is None:
                try:
                    while not self._stop_requested:
                        if deadline is not None and self._clock.now >= deadline:
                            break
                        self._clock.sleep(self._poll_interval_s)
                        sample = self._telemetry.poll(self._poll_interval_s)
                        if sample is not None:
                            self._frames += sample.frames
                            if self._metrics is not None:
                                self._metrics.record(sample)
                            if not sample.link_ok:
                                forced = True
                                break
                            if sample.state is AcquisitionState.ERROR:
                                fault_error = sample.last_error or "acquisition reported an error"
                                forced = True
                                break
                        exit_code = process.poll()
                        if exit_code is not None:
                            if self._can_restart(exit_code):
                                self._restarts += 1
                                self._log_restart(spec, exit_code)
                                self._clock.sleep(self._restart_backoff_s)
                                try:
                                    process = self._launcher.spawn(spec)
                                except Exception as exc:  # pragma: no cover
                                    restart_error = f"restart of acquisition failed: {exc}"
                                    fault_error = restart_error
                                    forced = True
                                    break
                                self._publish(ControlState.ACQUIRING)
                                continue
                            fault_error = f"acquisition exited unexpectedly (exit code {exit_code})"
                            forced = True
                            break
                except Exception as exc:  # pragma: no cover - defensive boundary
                    fault_error = f"acquisition error: {exc}"
                    forced = True
        finally:
            self._session.transition(ControlState.STOPPING)
            try:
                process.stop(self._stop_timeout_s)
            except Exception:  # pragma: no cover - defensive boundary
                process.kill()
            if telemetry_opened:
                try:
                    self._telemetry.close()
                except Exception:  # pragma: no cover - defensive boundary
                    pass

        # --- terminal outcome ----------------------------------------------
        if fault_error is not None:
            self._session.transition(ControlState.ERROR)
            return self._build_result(request, spec, started, ControlState.ERROR, fault_error)
        if forced:
            message = "acquisition aborted after link loss / packet timeout"
            self._session.transition(ControlState.ABORTED)
            return self._build_result(request, spec, started, ControlState.ABORTED, message)
        message = "stopped on request" if self._stop_requested else "observation completed"
        if self._restarts and not self._stop_requested:
            message = f"{message} ({self._restarts} acquisition restart(s))"
        self._session.transition(ControlState.COMPLETED)
        return self._build_result(request, spec, started, ControlState.COMPLETED, message)

    def _can_restart(self, exit_code: int) -> bool:
        """Whether a crashed AS (non-zero exit) may be restarted."""
        return exit_code != 0 and self._restarts < self._max_restarts

    def _log_restart(self, spec: AcquisitionSpec, exit_code: int) -> None:
        """Log a supervision restart (message built before the logging call)."""
        if self._log is None:
            return
        message = (
            f"acquisition crashed (exit code {exit_code}); "
            f"restart {self._restarts}/{self._max_restarts} for {spec.observation}"
        )
        self._log.warning(message)

    def _publish(self, state: ControlState, *, error: str | None = None) -> None:
        """Publish the lifecycle state to the metrics store and, when wired,
        to the persisted state store."""
        now = self._clock.now
        if self._metrics is not None:
            self._metrics.set_lifecycle(state, self._current, now, error=error)
        if self._state_store is not None:
            try:
                self._state_store.save(
                    state=state,
                    observation=self._current,
                    updated_utc=now,
                    message=error,
                )
            except OSError as exc:  # persistence is best-effort (e.g. /var/lib)
                if self._log is not None:
                    warning = f"failed to persist control state: {exc}"
                    self._log.warning(warning)
        if self._log is not None:
            message = f"lifecycle={state.value} observation={self._current} error={error}"
            self._log.info(message)

    def _build_result(
        self,
        request: ObservationRequest,
        spec: AcquisitionSpec,
        started: datetime,
        state: ControlState,
        message: str,
    ) -> ObservationResult:
        error: str | None = None
        if state is ControlState.ERROR or state is ControlState.ABORTED:
            self._last_error = message
            error = message
        self._publish(state, error=error)
        return ObservationResult(
            observation=request.name,
            state=state,
            output_path=spec.output_path,
            frames=self._frames,
            started_utc=started,
            ended_utc=self._clock.now,
            message=message,
        )
