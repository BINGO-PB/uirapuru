"""src/uirapuru_telescope/tests/control/unit/test_control_schedule.py

Observation schedule (Fase 2): ordering by ``utc_start`` (``None`` runs
first) and ``next_due`` selection used by the scheduler in Fase 3.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime, timedelta

from uirapuru_control.domain.models import ObservationRequest
from uirapuru_control.domain.schedule import ObservationSchedule

_BASE = datetime(2026, 9, 4, 0, 0, 0)


def _obs(name: str, start: datetime | None) -> ObservationRequest:
    return ObservationRequest(name=name, utc_start=start)


def test_schedule_sorts_and_iterates() -> None:
    later = _obs("later", _BASE + timedelta(hours=1))
    earlier = _obs("earlier", _BASE)
    asap = _obs("asap", None)
    schedule = ObservationSchedule.of(iter([later, earlier, asap]))
    assert [item.name for item in schedule] == ["asap", "earlier", "later"]
    assert len(schedule) == 3


def test_next_due() -> None:
    a = _obs("a", _BASE)
    b = _obs("b", _BASE + timedelta(minutes=5))
    schedule = ObservationSchedule.of([a, b])
    assert schedule.next_due() is a
    assert schedule.next_due(_BASE + timedelta(minutes=1)) is b
    assert schedule.next_due(_BASE + timedelta(minutes=10)) is None


def test_asap_request_always_due() -> None:
    asap = _obs("asap", None)
    fixed = _obs("fixed", _BASE + timedelta(hours=2))
    schedule = ObservationSchedule.of([fixed, asap])
    assert schedule.next_due(_BASE + timedelta(hours=1)) is asap


def test_empty_schedule() -> None:
    schedule = ObservationSchedule()
    assert len(schedule) == 0
    assert schedule.next_due() is None
