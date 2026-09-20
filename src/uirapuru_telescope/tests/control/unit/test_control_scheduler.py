"""src/uirapuru_telescope/tests/control/unit/test_control_scheduler.py

Scheduler (Fase 3): lifecycle of the acquisition and the SKARAB controller
driven by the domain state machine, using fake controller/launcher/telemetry/
clock ports — no real I/O. Covers the happy path, configuration failure,
forced stop on link loss, process crash, idempotent stop/shutdown and
port-only dependency.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import pytest

from uirapuru_control.application.scheduler import Scheduler, SchedulerBusyError
from uirapuru_control.domain.models import (
    AcquisitionSpec,
    ObservationRequest,
    SkarabConfig,
    TelemetrySample,
    build_acquisition_spec,
)
from uirapuru_control.domain.states import ControlState

_BASE = datetime(2026, 9, 4, 0, 0, 0)


def _sample(frames: int = 0, link_ok: bool = True, **kwargs: object) -> TelemetrySample:
    return TelemetrySample(utc=_BASE, frames=frames, link_ok=link_ok, **kwargs)


def _spec_for(request: ObservationRequest, path: str = "/tmp/obs.hdf") -> AcquisitionSpec:
    return build_acquisition_spec(request, output_path=path)


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self._now = start

    @property
    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


class FakeController:
    def __init__(self, ok: bool = True, events: list[str] | None = None) -> None:
        self.ok = ok
        self.events = events
        self.configs: list[SkarabConfig] = []

    def configure(self, config: SkarabConfig) -> bool:
        if self.events is not None:
            self.events.append("configure")
        self.configs.append(config)
        return self.ok


class FakeProcess:
    def __init__(self, exit_code: int | None = None, events: list[str] | None = None) -> None:
        self._exit_code = exit_code
        self.events = events
        self.stopped = False
        self.killed = False
        self.stop_timeout: float | None = None

    def stop(self, timeout_s: float) -> None:
        self.stopped = True
        self.stop_timeout = timeout_s
        if self.events is not None:
            self.events.append("process.stop")

    def kill(self) -> None:
        self.killed = True
        if self.events is not None:
            self.events.append("process.kill")

    def poll(self) -> int | None:
        return self._exit_code


class FakeLauncher:
    def __init__(self, process: FakeProcess) -> None:
        self.process = process
        self.spawned: list[AcquisitionSpec] = []

    def spawn(self, spec: AcquisitionSpec) -> FakeProcess:
        self.spawned.append(spec)
        return self.process


class FakeTelemetry:
    def __init__(self, samples: list[TelemetrySample], events: list[str] | None = None) -> None:
        self._samples = list(samples)
        self.events = events
        self.opened = False
        self.closed = False

    def open(self) -> None:
        self.opened = True
        if self.events is not None:
            self.events.append("telemetry.open")

    def poll(self, timeout_s: float) -> TelemetrySample | None:
        if self._samples:
            return self._samples.pop(0)
        return None

    def close(self) -> None:
        self.closed = True
        if self.events is not None:
            self.events.append("telemetry.close")


class SequenceProcess(FakeProcess):
    """A fake process whose ``poll`` walks a list of exit codes."""

    def __init__(self, exits: list[int | None]) -> None:
        super().__init__(exit_code=None)
        self._exits = list(exits)

    def poll(self) -> int | None:
        if self._exits:
            return self._exits.pop(0)
        return None


class QueueLauncher:
    """A launcher that hands out a queue of processes (one per spawn)."""

    def __init__(self, processes: list[FakeProcess]) -> None:
        self.processes = list(processes)
        self.spawned: list[AcquisitionSpec] = []

    def spawn(self, spec: AcquisitionSpec) -> FakeProcess:
        self.spawned.append(spec)
        return self.processes.pop(0)


class FakeStateStore:
    """Records every lifecycle snapshot persisted by the scheduler."""

    def __init__(self) -> None:
        self.saved: list[dict[str, object]] = []
        self._record: dict[str, object] | None = None

    def save(
        self,
        *,
        state: ControlState,
        observation: str | None = None,
        updated_utc: datetime | None = None,
        message: str | None = None,
    ) -> None:
        entry: dict[str, object] = {"state": state, "observation": observation, "message": message}
        self.saved.append(entry)
        self._record = dict(entry)

    def load(self) -> dict[str, object] | None:
        return self._record

    def clear(self) -> None:
        self._record = None


def _scheduler(
    clock: FakeClock,
    controller: FakeController,
    launcher: FakeLauncher,
    telemetry: FakeTelemetry,
    **kwargs: object,
) -> Scheduler:
    return Scheduler(
        controller=controller,
        launcher=launcher,
        telemetry=telemetry,
        clock=clock,
        **kwargs,
    )


def test_happy_path_completes() -> None:
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([_sample(frames=10, link_ok=True)])
    process = FakeProcess()
    launcher = FakeLauncher(process)
    controller = FakeController(ok=True)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.5)

    request = ObservationRequest(name="obs-1", duration_s=2.0)
    result = scheduler.run_observation(request, _spec_for(request))

    assert result.state is ControlState.COMPLETED
    assert scheduler.state is ControlState.COMPLETED
    assert result.output_path == "/tmp/obs.hdf"
    assert result.frames == 10
    assert result.ended_utc is not None
    assert controller.configs[0].fpg == ""
    assert launcher.spawned[0].observation == "obs-1"
    assert telemetry.opened and telemetry.closed
    assert process.stopped is True
    assert not scheduler.running


def test_shutdown_order() -> None:
    events: list[str] = []
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([], events=events)
    process = FakeProcess(events=events)
    launcher = FakeLauncher(process)
    controller = FakeController(ok=True, events=events)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.1)

    request = ObservationRequest(name="obs-order", duration_s=0.5)
    scheduler.run_observation(request, _spec_for(request))

    assert events == [
        "configure",
        "telemetry.open",
        "process.stop",
        "telemetry.close",
    ]


def test_controller_receives_fpg_and_registers(example_request) -> None:
    request: ObservationRequest = ObservationRequest.model_validate_json(
        example_request.read_text()
    )
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([_sample(frames=1)])
    launcher = FakeLauncher(FakeProcess())
    controller = FakeController(ok=True)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.5)

    result = scheduler.run_observation(request, _spec_for(request))
    assert result.state is ControlState.COMPLETED

    config = controller.configs[0]
    assert config.fpg == "inpe_decimation8_1k_fix.fpg"
    assert config.registers["fft_shift"] == 1023
    assert config.registers["acc_len"] == 366210


def test_configuration_failure_aborts_without_acquisition() -> None:
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([])
    launcher = FakeLauncher(FakeProcess())
    controller = FakeController(ok=False)
    scheduler = _scheduler(clock, controller, launcher, telemetry)

    request = ObservationRequest(name="obs-bad")
    result = scheduler.run_observation(request, _spec_for(request))

    assert result.state is ControlState.ABORTED
    assert scheduler.state is ControlState.ABORTED
    assert "configuration failed" in result.message
    assert launcher.spawned == []
    assert telemetry.opened is False


def test_link_loss_forces_stop_aborted() -> None:
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([_sample(frames=5, link_ok=True), _sample(frames=0, link_ok=False)])
    process = FakeProcess()
    launcher = FakeLauncher(process)
    controller = FakeController(ok=True)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.5)

    request = ObservationRequest(name="obs-link", duration_s=0.0)  # until stopped
    result = scheduler.run_observation(request, _spec_for(request))

    assert result.state is ControlState.ABORTED
    assert scheduler.state is ControlState.ABORTED
    assert "link loss" in result.message
    assert process.stopped is True
    assert telemetry.closed is True


def test_acquisition_crash_reports_error() -> None:
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([])
    process = FakeProcess(exit_code=7)
    launcher = FakeLauncher(process)
    controller = FakeController(ok=True)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.5)

    request = ObservationRequest(name="obs-crash", duration_s=0.0)
    result = scheduler.run_observation(request, _spec_for(request))

    assert result.state is ControlState.ERROR
    assert "exit code 7" in result.message
    assert process.stopped is True


def test_second_start_while_running_is_busy() -> None:
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([])  # no samples -> loops until a stop is requested
    process = FakeProcess()
    launcher = FakeLauncher(process)
    controller = FakeController(ok=True)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.01)

    request = ObservationRequest(name="obs-long", duration_s=0.0)
    results: list = []

    def _run() -> None:
        results.append(scheduler.run_observation(request, _spec_for(request)))

    thread = threading.Thread(target=_run)
    thread.start()
    for _ in range(1000):
        if scheduler.running:
            break
        time.sleep(0.001)
    assert scheduler.running

    with pytest.raises(SchedulerBusyError):
        scheduler.run_observation(request, _spec_for(request))

    scheduler.request_stop()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert results[0].state is ControlState.COMPLETED  # stopped on request
    assert process.stopped is True


def test_stop_is_idempotent_and_reset_allows_next_observation() -> None:
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([_sample(frames=2)])
    launcher = FakeLauncher(FakeProcess())
    controller = FakeController(ok=True)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.5)

    request = ObservationRequest(name="obs-first", duration_s=0.2)
    first = scheduler.run_observation(request, _spec_for(request))
    assert first.state is ControlState.COMPLETED

    # repeated stop requests are safe (idle/terminal)
    scheduler.request_stop()
    scheduler.request_stop()

    # a terminal session is reset automatically and can run again
    scheduler.request_stop()  # no-op while idle
    second = scheduler.run_observation(
        ObservationRequest(name="obs-second", duration_s=0.2), _spec_for(request)
    )
    assert second.state is ControlState.COMPLETED
    assert second.observation == "obs-second"


def test_as_crash_restarts_with_backoff_then_completes() -> None:
    """Supervision (Fase 7): a crashed AS is respawned once and the run
    completes."""
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([])
    crashing = SequenceProcess(exits=[7])  # crashes on the first poll
    healthy = FakeProcess()
    launcher = QueueLauncher([crashing, healthy])
    controller = FakeController(ok=True)
    scheduler = _scheduler(
        clock,
        controller,
        launcher,
        telemetry,
        poll_interval_s=0.5,
        max_restarts=1,
        restart_backoff_s=0.1,
    )

    request = ObservationRequest(name="obs-restart", duration_s=1.0)
    result = scheduler.run_observation(request, _spec_for(request))

    assert result.state is ControlState.COMPLETED, result.message
    assert scheduler.restarts == 1
    assert len(launcher.spawned) == 2
    assert "1 acquisition restart" in result.message


def test_as_repeated_crash_escalates_to_error() -> None:
    """Supervision (Fase 7): exhausting max_restarts escalates to ERROR."""
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([])
    processes = [
        SequenceProcess(exits=[9]),
        SequenceProcess(exits=[9]),
        SequenceProcess(exits=[9]),
    ]
    launcher = QueueLauncher(processes)
    controller = FakeController(ok=True)
    scheduler = _scheduler(
        clock,
        controller,
        launcher,
        telemetry,
        poll_interval_s=0.01,
        max_restarts=2,
        restart_backoff_s=0.01,
    )

    request = ObservationRequest(name="obs-crash-loop", duration_s=0.0)
    result = scheduler.run_observation(request, _spec_for(request))

    assert result.state is ControlState.ERROR
    assert "exit code 9" in result.message
    assert scheduler.restarts == 2
    assert len(launcher.spawned) == 3  # initial spawn + 2 restarts


def test_no_restarts_by_default_on_crash() -> None:
    """Supervision is opt-in: without max_restarts a crash is ERROR."""
    clock = FakeClock(_BASE)
    telemetry = FakeTelemetry([])
    launcher = QueueLauncher([SequenceProcess(exits=[3])])
    controller = FakeController(ok=True)
    scheduler = _scheduler(clock, controller, launcher, telemetry, poll_interval_s=0.5)

    request = ObservationRequest(name="obs-crash-default", duration_s=0.0)
    result = scheduler.run_observation(request, _spec_for(request))

    assert result.state is ControlState.ERROR
    assert scheduler.restarts == 0
    assert len(launcher.spawned) == 1


def test_state_store_receives_lifecycle_snapshots() -> None:
    """Persistence (Fase 7): every lifecycle transition is persisted."""
    clock = FakeClock(_BASE)
    store = FakeStateStore()
    telemetry = FakeTelemetry([_sample(frames=3)])
    launcher = FakeLauncher(FakeProcess())
    controller = FakeController(ok=True)
    scheduler = Scheduler(
        controller=controller,
        launcher=launcher,
        telemetry=telemetry,
        clock=clock,
        poll_interval_s=0.5,
        state_store=store,
    )

    request = ObservationRequest(name="obs-persist", duration_s=0.5)
    result = scheduler.run_observation(request, _spec_for(request))
    assert result.state is ControlState.COMPLETED

    states = [entry["state"] for entry in store.saved]
    assert states == [
        ControlState.CONFIGURING,
        ControlState.CONFIGURED,
        ControlState.ACQUIRING,
        ControlState.COMPLETED,
    ]
    assert store.saved[-1]["observation"] == "obs-persist"
