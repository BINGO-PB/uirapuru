"""src/uirapuru_telescope/tests/acquire/test_ansi.py

ANSI color helpers (disabled -> plain text).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_acquire.skarab import ansi


def test_colorize_disabled_returns_plain() -> None:
    assert ansi.colorize("status ok", "green", enabled=False) == "status ok"


def test_colorize_enabled_wraps() -> None:
    assert ansi.colorize("x", "green", enabled=True) == "\033[32mx\033[0m"


def test_banner_and_key_value() -> None:
    assert ansi.banner("cfg", enabled=False) == "== cfg =="
    assert "name:" in ansi.key_value("name", "value", enabled=False)
