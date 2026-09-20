"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/daemon.py

Background-daemon helper for ``--daemon``: double-fork, detach from the
controlling terminal and redirect stdio to ``/dev/null``.

# BINGO Collaboration
# @BINGO-PB
"""

import os
import sys


def daemonize():
    """Detach the process into the background (Unix)."""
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
