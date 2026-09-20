"""src/uirapuru_telescope/tests/acquire/test_py27_syntax.py

Guards the SKARAB-side layer of ``uirapuru_acquire`` against Python-3-only
syntax: only the code that actually runs on the acquisition machine from a
conda Python 2.7 environment must stay in the common subset (no type
annotations, f-strings, dataclasses, ``__future__`` annotations). Mirrors the
``sdhdf_27`` guard.

The scope is ``src/uirapuru_acquire/skarab/`` plus the modules shared with the
Python-3 receiver (``frame`` and ``ports``), which the SKARAB layer imports.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import uirapuru_acquire

ACQUIRE_DIR = Path(uirapuru_acquire.__file__).resolve().parent

# Python 2.7-compatible scope: the SKARAB layer and the modules it shares with
# the (Python 3) receiver.
PY27_ROOTS = (ACQUIRE_DIR / "skarab",)
PY27_SHARED = (ACQUIRE_DIR / "frame.py", ACQUIRE_DIR / "ports.py")

# (regex, label) — Python-3-only constructs forbidden in the controller.
PY3_ONLY = [
    (r'(?<![A-Za-z0-9_])f["\']', "f-string"),
    (r"def\s+\w+\s*\([^)]*\)\s*->", "return type annotation"),
    (r"def\s+\w+\s*\([^)]*\*,", "keyword-only argument"),
    (r"from\s+__future__\s+import\s+annotations", "future annotations"),
    (r":=", "walrus operator"),
    (r"yield\s+from\b", "yield from"),
    (r"@dataclass", "dataclass decorator"),
]


def _source_files() -> list[Path]:
    files = [path for root in PY27_ROOTS for path in sorted(root.rglob("*.py"))]
    files += [path for path in PY27_SHARED if path.is_file()]
    return sorted(files)


def test_py27_scope_is_not_empty() -> None:
    """The guard must never pass by scanning nothing (or the wrong tree)."""
    for root in PY27_ROOTS:
        assert root.is_dir(), f"missing py2.7 layer: {root}"
    files = _source_files()
    assert len(files) > 5, f"suspiciously few py2.7 files: {files}"


@pytest.mark.parametrize(("pattern", "label"), PY3_ONLY)
def test_no_python3_only_syntax(pattern: str, label: str) -> None:
    for path in _source_files():
        text = path.read_text()
        assert not re.search(pattern, text), f"{path.name}: {label} ({pattern!r})"


def test_package_imports() -> None:
    assert uirapuru_acquire.__version__ == "0.1.0"
