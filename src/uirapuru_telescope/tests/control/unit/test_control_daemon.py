"""src/uirapuru_telescope/tests/control/unit/test_control_daemon.py

Daemon helpers (Fase 7): the PID file record (write/read/remove) used for the
single-instance guard and supervision. ``daemonize`` (double-fork) is not
exercised here because it detaches the test process.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
from pathlib import Path

from uirapuru_control.adapters.daemon import read_pid_file, remove_pid_file, write_pid_file


def test_write_read_remove_pid_file(tmp_path: Path) -> None:
    path = tmp_path / "run" / "uirapuru_control.pid"
    write_pid_file(path)
    assert path.is_file()
    assert read_pid_file(path) == os.getpid()
    remove_pid_file(path)
    assert not path.exists()
    assert read_pid_file(path) is None


def test_write_pid_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "uirapuru_control.pid"
    write_pid_file(path)
    write_pid_file(path)
    assert read_pid_file(path) == os.getpid()


def test_read_pid_missing_or_invalid(tmp_path: Path) -> None:
    assert read_pid_file(tmp_path / "missing.pid") is None
    bad = tmp_path / "bad.pid"
    bad.write_text("not-a-number")
    assert read_pid_file(bad) is None
