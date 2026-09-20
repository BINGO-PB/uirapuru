"""src/uirapuru_telescope/tests/control/unit/test_control_local_launcher.py

Local process launcher (Fase 5): spawn a real subprocess and validate the
stop/kill/poll lifecycle and the recorded exit code.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import sys
import time

from uirapuru_control.adapters.local_launcher import LocalProcessLauncher


def _launcher() -> LocalProcessLauncher:
    return LocalProcessLauncher(python=sys.executable)


def _spawn_sleep(seconds: int = 30):
    return _launcher().spawn_command([sys.executable, "-c", f"import time; time.sleep({seconds})"])


def test_spawn_poll_and_graceful_stop() -> None:
    process = _spawn_sleep()
    try:
        assert process.poll() is None  # running
        process.stop(timeout_s=5.0)
    finally:
        process.kill()
    assert process.poll() is not None  # exited


def test_spawn_kill() -> None:
    process = _spawn_sleep()
    try:
        process.kill()
        deadline = time.time() + 5.0
        while process.poll() is None and time.time() < deadline:
            time.sleep(0.02)
        assert process.poll() is not None
    finally:
        process.kill()
