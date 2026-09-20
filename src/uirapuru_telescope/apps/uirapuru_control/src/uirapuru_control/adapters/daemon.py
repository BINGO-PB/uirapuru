"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/daemon.py

Background-daemon helpers for ``uirapuru_control run --daemon`` (Fase 7),
mirroring the Uirapuru apps pattern (``uirapuru_acquire/daemon.py``): a Unix
double-fork detaches the process from the controlling terminal and redirects
stdio to ``/dev/null``; a PID file records the live process so ``status`` /
supervision can detect and clean up stale runs.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def daemonize() -> None:
    """Detach the process into the background (Unix double-fork)."""
    try:
        pid = os.fork()
    except OSError:
        return
    if pid > 0:
        os._exit(0)

    os.setsid()

    try:
        pid = os.fork()
    except OSError:
        return
    if pid > 0:
        os._exit(0)

    sys.stdout.flush()
    sys.stderr.flush()
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, sys.stdin.fileno())
    os.dup2(devnull, sys.stdout.fileno())
    os.dup2(devnull, sys.stderr.fileno())


def write_pid_file(path: str | Path) -> None:
    """Write the current PID to ``path`` (creating parent directories)."""
    pid_path = Path(path)
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    message = f"{os.getpid()}\n"
    pid_path.write_text(message)


def read_pid_file(path: str | Path) -> int | None:
    """Return the PID stored at ``path``, or ``None`` when absent/invalid."""
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def remove_pid_file(path: str | Path) -> None:
    """Remove the PID file (if present)."""
    Path(path).unlink(missing_ok=True)
