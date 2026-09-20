"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/system_clock.py

Real wall-clock adapter for the :class:`ClockPort`: used when the scheduler
runs with real time (integration/E2E), as opposed to the deterministic fake
clocks used in unit tests.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import time as _time
from datetime import datetime, timezone


class SystemClock:
    """Returns the current UTC time and sleeps for real."""

    @property
    def now(self) -> datetime:
        """Current UTC wall-clock time."""
        return datetime.now(timezone.utc)

    def sleep(self, seconds: float) -> None:
        """Block for ``seconds`` real time."""
        _time.sleep(seconds)
