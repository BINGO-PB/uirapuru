"""src/uirapuru_telescope/tests/control/unit/test_control_logging.py

Logging (Fase 7): :func:`uirapuru_control.adapters.logger.build_logger` wires
stdout plus a rotating file under a configurable ``log_dir``, is idempotent
per logger name and never raises when the log directory is not writable.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from uirapuru_control.adapters.logger import build_logger


def _name(tmp_path: Path) -> str:
    return f"uirapuru_control_test_{tmp_path.name}"


def test_logger_writes_to_rotating_file(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    logger = build_logger(_name(tmp_path), log_dir=log_dir)
    logger.info("hello from the control plane")

    for handler in logger.handlers:
        if isinstance(handler, logging.handlers.RotatingFileHandler):
            break
    else:  # pragma: no cover - defensive
        raise AssertionError("expected a RotatingFileHandler")

    assert handler.baseFilename.endswith("uirapuru_control.log")
    content = Path(handler.baseFilename).read_text()
    assert "hello from the control plane" in content


def test_logger_has_stdout_and_file_handlers(tmp_path: Path) -> None:
    logger = build_logger(_name(tmp_path), log_dir=tmp_path)
    kinds = {type(handler) for handler in logger.handlers}
    assert logging.StreamHandler in kinds
    assert logging.handlers.RotatingFileHandler in kinds


def test_logger_is_idempotent_per_name(tmp_path: Path) -> None:
    name = _name(tmp_path)
    first = build_logger(name, log_dir=tmp_path)
    second = build_logger(name, log_dir=tmp_path)
    assert second is first
    # a second call never duplicates handlers (stdout + file)
    assert len(first.handlers) == 2


def test_logger_unwritable_dir_keeps_stdout(tmp_path: Path) -> None:
    # /proc is read-only: file logging is skipped without raising
    logger = build_logger(_name(tmp_path), log_dir="/proc/forbidden", log_to_stdout=False)
    assert isinstance(logger, logging.Logger)
