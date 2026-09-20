"""src/uirapuru_telescope/tests/control/unit/test_control_state.py

Persisted control state (Fase 7): the :class:`JsonStateStore` adapter saves
lifecycle snapshots atomically (with a ``terminal`` flag for recovery
detection), loads them back and clears them.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from uirapuru_control.adapters.json_state import JsonStateStore
from uirapuru_control.domain.states import ControlState


def test_save_load_roundtrip_terminal(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = JsonStateStore(path)
    utc = datetime(2026, 9, 5, 12, 0, 0, tzinfo=timezone.utc)
    store.save(
        state=ControlState.COMPLETED,
        observation="obs-1",
        updated_utc=utc,
        message="observation completed",
    )

    record = store.load()
    assert record is not None
    assert record["state"] == "completed"
    assert record["terminal"] is True
    assert record["observation"] == "obs-1"
    assert record["message"] == "observation completed"
    assert record["updated_utc"] == utc.isoformat()


def test_save_load_interrupted_is_not_terminal(tmp_path: Path) -> None:
    store = JsonStateStore(tmp_path / "state.json")
    store.save(state=ControlState.ACQUIRING, observation="obs-1")
    record = store.load()
    assert record is not None
    assert record["state"] == "acquiring"
    assert record["terminal"] is False


def test_load_missing_or_invalid_returns_none(tmp_path: Path) -> None:
    assert JsonStateStore(tmp_path / "missing.json").load() is None
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert JsonStateStore(bad).load() is None


def test_clear_removes_snapshot(tmp_path: Path) -> None:
    store = JsonStateStore(tmp_path / "state.json")
    store.save(state=ControlState.CONFIGURING)
    assert store.load() is not None
    store.clear()
    assert store.load() is None
