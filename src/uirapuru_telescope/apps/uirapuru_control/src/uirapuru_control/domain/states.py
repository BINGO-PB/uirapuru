"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/domain/states.py

Control-plane state machine for a SKARAB observation.

States and transitions mirror the success/failure flow of
``Observations/Uirapuru_24h_31082026/skarab_control_flow.md``: configure the
SKARAB (load FPG/registers), start the acquisition software, stream data,
then stop cleanly or abort on a configuration/link failure. Fase 3 (the
scheduler) drives this machine; this module only defines the contract.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from enum import Enum
from typing import Final


class ControlState(str, Enum):
    """Lifecycle state of a control session (one observation)."""

    IDLE = "idle"
    CONFIGURING = "configuring"
    CONFIGURED = "configured"
    ACQUIRING = "acquiring"
    STOPPING = "stopping"
    COMPLETED = "completed"
    ABORTED = "aborted"
    ERROR = "error"


class TransitionError(RuntimeError):
    """Raised when a control state transition is not allowed."""


_TERMINAL: Final[frozenset[ControlState]] = frozenset(
    {ControlState.COMPLETED, ControlState.ABORTED, ControlState.ERROR}
)

_ALLOWED: Final[dict[ControlState, frozenset[ControlState]]] = {
    # an operator requests an observation -> begin configuring the SKARAB
    ControlState.IDLE: frozenset({ControlState.CONFIGURING}),
    # configure ok (fpg/registers) -> ready to acquire; failure -> abort
    ControlState.CONFIGURING: frozenset(
        {ControlState.CONFIGURED, ControlState.ABORTED, ControlState.ERROR}
    ),
    # schedule/start acquisition, or release the configuration (back to idle)
    ControlState.CONFIGURED: frozenset({ControlState.ACQUIRING, ControlState.IDLE}),
    # normal stop or forced stop (link loss/timeout) -> stopping; fatal error
    ControlState.ACQUIRING: frozenset({ControlState.STOPPING, ControlState.ERROR}),
    # teardown finished cleanly (completed), with a fault (aborted), or failed
    ControlState.STOPPING: frozenset(
        {ControlState.COMPLETED, ControlState.ABORTED, ControlState.ERROR}
    ),
    # terminal states can only be reset for a new session
    ControlState.COMPLETED: frozenset({ControlState.IDLE}),
    ControlState.ABORTED: frozenset({ControlState.IDLE}),
    ControlState.ERROR: frozenset({ControlState.IDLE}),
}


def is_terminal(state: ControlState) -> bool:
    """Return whether ``state`` is a terminal state of the lifecycle."""
    return state in _TERMINAL


def is_allowed(current: ControlState, target: ControlState) -> bool:
    """Return whether ``current -> target`` is a valid transition."""
    return target in _ALLOWED[current]


def require_transition(current: ControlState, target: ControlState) -> ControlState:
    """Validate ``current -> target`` and return ``target``.

    Raises :class:`TransitionError` when the transition is not allowed.
    """
    if not is_allowed(current, target):
        message = f"invalid transition: {current.value} -> {target.value}"
        raise TransitionError(message)
    return target


class ControlSession:
    """Stateful guard over :class:`ControlState` transitions.

    The scheduler (Fase 3) owns one session per observation and advances it
    through :meth:`transition`; :meth:`reset` returns a finished session to
    ``IDLE`` for the next observation.
    """

    def __init__(self, state: ControlState = ControlState.IDLE) -> None:
        self._state = state

    @property
    def state(self) -> ControlState:
        """Current control state."""
        return self._state

    def transition(self, target: ControlState) -> ControlState:
        """Advance to ``target`` (raises :class:`TransitionError` if invalid)."""
        self._state = require_transition(self._state, target)
        return self._state

    def reset(self) -> ControlState:
        """Return to ``IDLE`` from a terminal (or ``CONFIGURED``) state."""
        self._state = require_transition(self._state, ControlState.IDLE)
        return self._state
