"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/json_state.py

JSON persistence adapter for the control lifecycle (Fase 7): implements
:class:`StateStorePort` by writing a small snapshot next to the observation
outputs / under the configured ``state_path``. Writes are atomic (temp file +
``os.replace``) so a crash mid-write never corrupts the last known state.

The snapshot records the control state, the active observation, the last
update time and a message; ``terminal`` is stored so the ``status`` command
can tell a finished session from an interrupted one.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from uirapuru_control.domain.states import ControlState, is_terminal


class JsonStateStore:
    """Reads/writes the control-state snapshot as a JSON file."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        """Path of the persisted state file."""
        return self._path

    def save(
        self,
        *,
        state: ControlState,
        observation: str | None = None,
        updated_utc: datetime | None = None,
        message: str | None = None,
    ) -> None:
        """Atomically store the current lifecycle snapshot."""
        payload: dict[str, object] = {
            "state": state.value,
            "terminal": is_terminal(state),
        }
        if observation is not None:
            payload["observation"] = observation
        if updated_utc is not None:
            payload["updated_utc"] = updated_utc.isoformat()
        if message is not None:
            payload["message"] = message
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, sort_keys=True, indent=2))
        os.replace(temp, self._path)

    def load(self) -> dict[str, object] | None:
        """Return the persisted snapshot, or ``None`` when absent/invalid."""
        try:
            data = json.loads(self._path.read_text())
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        return data

    def clear(self) -> None:
        """Remove the persisted snapshot file (if any)."""
        self._path.unlink(missing_ok=True)
