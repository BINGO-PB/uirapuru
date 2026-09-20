"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/application/metrics.py

In-memory metrics store implementing :class:`MetricsStorePort`: aggregates
telemetry samples (frames/drops), tracks the control lifecycle and computes a
rate over a sliding time window. The scheduler feeds it (Fase 4); the HTTP
adapter serves its snapshot to the Dashboard.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections import deque
from datetime import datetime

from uirapuru_control.domain.models import MetricsSnapshot, TelemetrySample
from uirapuru_control.domain.states import ControlState
from uirapuru_control.ports.clock import ClockPort


class MetricsStore:
    """Aggregator with an all-time total and a sliding rate window."""

    def __init__(self, clock: ClockPort, window_s: float = 60.0) -> None:
        self._clock = clock
        self._window_s = window_s
        self._state = ControlState.IDLE
        self._observation: str | None = None
        self._updated_utc: datetime | None = None
        self._total_frames = 0
        self._total_dropped = 0
        self._last_error: str | None = None
        self._window: deque[tuple[datetime, int]] = deque()

    def reset(self) -> None:
        """Clear accumulated metrics (start of a new observation)."""
        self._state = ControlState.IDLE
        self._observation = None
        self._updated_utc = None
        self._total_frames = 0
        self._total_dropped = 0
        self._last_error = None
        self._window.clear()

    def set_lifecycle(
        self,
        state: ControlState,
        observation: str | None,
        utc: datetime,
        *,
        error: str | None = None,
    ) -> None:
        """Record the current control lifecycle state."""
        self._state = state
        self._observation = observation
        self._updated_utc = utc
        if error is not None:
            self._last_error = error

    def record(self, sample: TelemetrySample) -> None:
        """Accumulate one telemetry sample into totals and the rate window."""
        self._total_frames += sample.frames
        self._total_dropped += sample.dropped
        self._updated_utc = sample.utc
        if sample.last_error is not None:
            self._last_error = sample.last_error
        self._window.append((sample.utc, sample.frames))
        self._prune(sample.utc)

    def snapshot(self) -> MetricsSnapshot:
        """Return the accumulated snapshot served by the Monitor."""
        return MetricsSnapshot(
            state=self._state,
            observation=self._observation,
            updated_utc=self._updated_utc,
            total_frames=self._total_frames,
            total_dropped=self._total_dropped,
            rate_hz=self._window_rate(),
            last_error=self._last_error,
        )

    def _prune(self, latest: datetime) -> None:
        """Drop samples older than the rate window (keep at least one)."""
        if self._window_s <= 0 or len(self._window) < 2:
            return
        while len(self._window) > 1:
            oldest = self._window[0][0]
            if (latest - oldest).total_seconds() > self._window_s:
                self._window.popleft()
            else:
                break

    def _window_rate(self) -> float | None:
        """Frames per second over the current window (None when too few)."""
        if len(self._window) < 2:
            return None
        first = self._window[0][0]
        last = self._window[-1][0]
        span = (last - first).total_seconds()
        if span <= 0:
            return None
        frames = sum(frame for _, frame in self._window)
        return frames / span
