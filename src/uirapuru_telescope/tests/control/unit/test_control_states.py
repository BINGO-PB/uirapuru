"""src/uirapuru_telescope/tests/control/unit/test_control_states.py

Control state machine (Fase 2): valid/invalid transitions of the SKARAB
observation lifecycle (traceable to ``skarab_control_flow.md``) plus
``ControlSession`` behaviour and terminal-state checks.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import pytest

from uirapuru_control.domain.states import (
    ControlSession,
    ControlState,
    TransitionError,
    is_allowed,
    is_terminal,
    require_transition,
)

_IDLE = ControlState.IDLE
_CONFIGURING = ControlState.CONFIGURING
_CONFIGURED = ControlState.CONFIGURED
_ACQUIRING = ControlState.ACQUIRING
_STOPPING = ControlState.STOPPING
_COMPLETED = ControlState.COMPLETED
_ABORTED = ControlState.ABORTED
_ERROR = ControlState.ERROR

_VALID = [
    (_IDLE, _CONFIGURING, "operator requests an observation"),
    (_CONFIGURING, _CONFIGURED, "configuration ok (fpg/registers applied)"),
    (_CONFIGURING, _ABORTED, "configuration failure (bad fpg / register no answer)"),
    (_CONFIGURED, _ACQUIRING, "schedule and start the acquisition"),
    (_ACQUIRING, _STOPPING, "normal stop (link ok)"),
    (_ACQUIRING, _STOPPING, "forced stop (link loss / packet timeout)"),
    (_STOPPING, _COMPLETED, "acquisition finished cleanly"),
    (_STOPPING, _ABORTED, "stopped because of a fault"),
    (_COMPLETED, _IDLE, "reset for the next observation"),
    (_ABORTED, _IDLE, "reset for the next observation"),
    (_ERROR, _IDLE, "reset after an error"),
]

_INVALID = [
    (_IDLE, _ACQUIRING),  # must configure first
    (_IDLE, _COMPLETED),
    (_CONFIGURING, _IDLE),
    (_CONFIGURED, _COMPLETED),  # must stop before completing
    (_ACQUIRING, _COMPLETED),
    (_ACQUIRING, _CONFIGURED),
    (_STOPPING, _CONFIGURING),
    (_STOPPING, _ACQUIRING),
    (_COMPLETED, _CONFIGURING),
    (_ABORTED, _ACQUIRING),
    (_ERROR, _ACQUIRING),
]


@pytest.mark.parametrize(
    ("current", "target", "edge"),
    _VALID,
    ids=[f"{a.value}->{b.value}" for a, b, _ in _VALID],
)
def test_valid_transitions(current: ControlState, target: ControlState, edge: str) -> None:
    assert is_allowed(current, target), edge
    assert require_transition(current, target) is target


@pytest.mark.parametrize(
    ("current", "target"),
    _INVALID,
    ids=[f"{a.value}->{b.value}" for a, b in _INVALID],
)
def test_invalid_transitions_raise(current: ControlState, target: ControlState) -> None:
    assert not is_allowed(current, target)
    with pytest.raises(TransitionError) as excinfo:
        require_transition(current, target)
    assert current.value in str(excinfo.value)
    assert target.value in str(excinfo.value)


def test_happy_path_session() -> None:
    session = ControlSession()
    assert session.state is _IDLE
    session.transition(_CONFIGURING)
    session.transition(_CONFIGURED)
    session.transition(_ACQUIRING)
    session.transition(_STOPPING)
    assert session.transition(_COMPLETED) is _COMPLETED
    assert is_terminal(session.state)
    session.reset()
    assert session.state is _IDLE


def test_configuration_failure_session() -> None:
    session = ControlSession()
    session.transition(_CONFIGURING)
    assert session.transition(_ABORTED) is _ABORTED
    assert is_terminal(session.state)
    with pytest.raises(TransitionError):
        session.transition(_ACQUIRING)  # aborted runs never acquire
    session.reset()
    assert session.state is _IDLE


def test_forced_stop_session() -> None:
    session = ControlSession()
    session.transition(_CONFIGURING)
    session.transition(_CONFIGURED)
    session.transition(_ACQUIRING)
    session.transition(_STOPPING)  # forced stop on link loss
    assert session.transition(_ABORTED) is _ABORTED
    assert is_terminal(session.state)


def test_terminal_states() -> None:
    for state in (_COMPLETED, _ABORTED, _ERROR):
        assert is_terminal(state)
    for state in (_IDLE, _CONFIGURING, _CONFIGURED, _ACQUIRING, _STOPPING):
        assert not is_terminal(state)


def test_flow_traceability() -> None:
    """Every edge of ``skarab_control_flow.md`` maps to an allowed transition."""
    flow_edges = [
        (_IDLE, _CONFIGURING),  # Usuario solicita observacao -> configurar
        (_CONFIGURING, _CONFIGURED),  # configuracao ok
        (_CONFIGURING, _ABORTED),  # falha de configuracao -> aborta
        (_CONFIGURED, _ACQUIRING),  # agendar aquisicao / start
        (_ACQUIRING, _STOPPING),  # parada normal ou forçada (link loss)
        (_STOPPING, _COMPLETED),  # confirmação de término
    ]
    for current, target in flow_edges:
        assert is_allowed(current, target), f"{current.value} -> {target.value}"
