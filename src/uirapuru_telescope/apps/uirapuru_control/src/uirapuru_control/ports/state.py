"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/ports/state.py

Port for persisting the control-plane lifecycle state (Fase 7). The
scheduler writes a snapshot on every meaningful transition, so after a
crash/restart of ``uirapuru_control`` the ``status`` command can report the
last known state and the operator can recover an interrupted observation
safely. Concrete adapters store it as JSON (see ``adapters/json_state.py``).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from uirapuru_control.domain.states import ControlState


class StateStorePort(Protocol):
    """Persists/reads the last control-lifecycle snapshot."""

    def save(
        self,
        *,
        state: ControlState,
        observation: str | None = None,
        updated_utc: datetime | None = None,
        message: str | None = None,
    ) -> None:
        """Atomically store the current lifecycle snapshot."""
        ...

    def load(self) -> dict[str, object] | None:
        """Return the persisted snapshot (JSON dict), or ``None`` when absent."""
        ...

    def clear(self) -> None:
        """Remove any persisted snapshot (start of a fresh session)."""
        ...
