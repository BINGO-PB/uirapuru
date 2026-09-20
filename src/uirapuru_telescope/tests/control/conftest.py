"""src/uirapuru_telescope/tests/control/conftest.py

Fixtures for the uirapuru_control test suite: the workspace root, the
shipped observation plan and a helper that writes an arbitrary plan into
``tmp_path``.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def workspace_root() -> Path:
    """Root of the uv workspace (parent of ``apps/``, ``examples/`` and ``tests/``)."""
    return WORKSPACE_ROOT


@pytest.fixture
def example_plan() -> Path:
    """Path of the shipped observation plan (``examples/observation.toml``)."""
    return WORKSPACE_ROOT / "examples" / "observation.toml"


@pytest.fixture
def example_request() -> Path:
    """Path of the shipped example observation request (JSON)."""
    return WORKSPACE_ROOT / "examples" / "observation_request.json"


@pytest.fixture
def write_plan(tmp_path: Path) -> Callable[[str], Path]:
    """Write a TOML string into ``tmp_path/observation.toml`` and return its path."""

    def _write(text: str) -> Path:
        path = tmp_path / "observation.toml"
        path.write_text(text)
        return path

    return _write
