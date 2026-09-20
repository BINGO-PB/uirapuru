"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/ports/clock.py

Port for time, so the scheduler (Fase 3) is deterministic in tests: a fake
clock advances explicitly instead of sleeping in real time.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol


class ClockPort(Protocol):
    """Time source used by the scheduler."""

    @property
    def now(self) -> datetime:
        """Current scheduler time (UTC)."""
        ...

    def sleep(self, seconds: float) -> None:
        """Advance time by ``seconds`` (no-op in fake clocks)."""
        ...
