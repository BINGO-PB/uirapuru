"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/domain/schedule.py

A simple, immutable observation schedule: an ordered collection of
``ObservationRequest`` items. Ordering is by ``utc_start`` (``None`` means
"run as soon as possible", i.e. first). The scheduler (Fase 3) decides
*when* to start each item; this module only keeps the queue.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from uirapuru_control.domain.models import ObservationRequest


def _sort_key(item: ObservationRequest) -> tuple[int, str]:
    """Requests without a fixed UTC start run first; then by UTC start."""
    if item.utc_start is None:
        return (0, "")
    return (1, item.utc_start.isoformat())


@dataclass(frozen=True)
class ObservationSchedule:
    """Ordered queue of observation requests (earliest first)."""

    observations: tuple[ObservationRequest, ...] = ()

    @classmethod
    def of(cls, requests: Iterator[ObservationRequest]) -> ObservationSchedule:
        """Build a schedule sorted by start order from an iterable of requests."""
        return cls(tuple(sorted(requests, key=_sort_key)))

    def __len__(self) -> int:
        return len(self.observations)

    def __iter__(self) -> Iterator[ObservationRequest]:
        return iter(self.observations)

    def next_due(self, after: datetime | None = None) -> ObservationRequest | None:
        """Return the first request not due before ``after`` (None = any).

        A request with no fixed ``utc_start`` is always considered due.
        """
        for item in self.observations:
            if item.utc_start is None or after is None or item.utc_start >= after:
                return item
        return None
