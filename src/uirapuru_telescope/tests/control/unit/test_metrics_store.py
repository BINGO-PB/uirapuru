"""src/uirapuru_telescope/tests/control/unit/test_metrics_store.py

MetricsStore (Fase 4): totals, lifecycle state and windowed rate aggregation
with a deterministic fake clock.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime, timedelta

from uirapuru_control.application.metrics import MetricsStore
from uirapuru_control.domain.models import TelemetrySample
from uirapuru_control.domain.states import ControlState

_BASE = datetime(2026, 9, 4, 0, 0, 0)


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self._now = start

    @property
    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


def _sample(utc: datetime, frames: int = 0, dropped: int = 0, **kwargs: object) -> TelemetrySample:
    return TelemetrySample(utc=utc, frames=frames, dropped=dropped, **kwargs)


def test_totals_and_lifecycle() -> None:
    clock = FakeClock(_BASE)
    store = MetricsStore(clock)
    store.set_lifecycle(ControlState.ACQUIRING, "obs-1", _BASE)
    store.record(_sample(_BASE, frames=10, dropped=1))
    store.record(_sample(_BASE + timedelta(seconds=1), frames=20))

    snapshot = store.snapshot()
    assert snapshot.state is ControlState.ACQUIRING
    assert snapshot.observation == "obs-1"
    assert snapshot.total_frames == 30
    assert snapshot.total_dropped == 1
    assert snapshot.rate_hz is not None
    assert abs(snapshot.rate_hz - 30.0) < 1e-6


def test_reset_clears_accumulation() -> None:
    clock = FakeClock(_BASE)
    store = MetricsStore(clock)
    store.set_lifecycle(ControlState.ACQUIRING, "obs-1", _BASE)
    store.record(_sample(_BASE, frames=5))
    store.reset()

    snapshot = store.snapshot()
    assert snapshot.state is ControlState.IDLE
    assert snapshot.observation is None
    assert snapshot.total_frames == 0
    assert snapshot.total_dropped == 0
    assert snapshot.rate_hz is None


def test_rate_needs_two_samples() -> None:
    clock = FakeClock(_BASE)
    store = MetricsStore(clock)
    store.record(_sample(_BASE, frames=10))
    assert store.snapshot().rate_hz is None


def test_last_error_from_sample_and_lifecycle() -> None:
    clock = FakeClock(_BASE)
    store = MetricsStore(clock)
    store.record(_sample(_BASE, frames=1, last_error="telemetry error"))
    assert store.snapshot().last_error == "telemetry error"

    store.set_lifecycle(ControlState.ABORTED, "obs-1", _BASE, error="configuration failed")
    assert store.snapshot().last_error == "configuration failed"


def test_window_prunes_old_samples() -> None:
    clock = FakeClock(_BASE)
    store = MetricsStore(clock, window_s=4.0)
    store.record(_sample(_BASE, frames=100))
    store.record(_sample(_BASE + timedelta(seconds=1), frames=1))
    store.record(_sample(_BASE + timedelta(seconds=5), frames=1))  # pushes t0 out

    snapshot = store.snapshot()
    assert snapshot.total_frames == 102  # totals keep everything
    assert snapshot.rate_hz is not None
    # window holds the last two samples (t1 and t5): span 4s, 2 frames
    assert abs(snapshot.rate_hz - (2 / 4)) < 1e-6
