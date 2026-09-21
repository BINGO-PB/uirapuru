"""src/uirapuru_telescope/tests/orchestrator/test_orchestrator_startup.py

The orchestrator's startup contract: no producer is started before its
consumer is actually **listening**.

The recorder builds its catalog link and creates the SDHDF file before it
binds its port -- seconds of work -- so a fixed delay either drops the first
seconds of every observation or, when a stop arrives meanwhile, loses the
whole recording. The chain therefore probes the port (a bind that fails means
the child holds it) and refuses to start the producer until then.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

from uirapuru_orchestrator.orchestrator import Orchestrator

_HOLD_PORT = (
    "import socket, time\n"
    "sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
    "sock.bind(('127.0.0.1', {port}))\n"
    "time.sleep(60)\n"
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_wait_listening_detects_a_bound_consumer() -> None:
    port = _free_port()
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLD_PORT.format(port=port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        time.sleep(0.4)  # let it bind
        assert Orchestrator([], startup_timeout_s=5.0)._wait_listening(holder, port) is True
    finally:
        holder.kill()
        holder.wait()


def test_wait_listening_gives_up_when_the_child_exits() -> None:
    """A consumer that died is not going to bind, so there is nothing to wait for."""
    dead = subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])
    dead.wait()
    assert Orchestrator([], startup_timeout_s=5.0)._wait_listening(dead, _free_port()) is False


def test_producer_is_not_started_when_the_consumer_never_listens(tmp_path: Path) -> None:
    """The chain stops with a failure instead of streaming into the void."""
    marker = tmp_path / "producer-ran"
    orchestrator = Orchestrator(
        [sys.executable, "-c", "import time; time.sleep(60)"],  # never binds
        control_cmd=[
            sys.executable,
            "-c",
            f"open({str(marker)!r}, 'w').close()",
        ],
        settle=0.05,
        bind_port=_free_port(),
        startup_timeout_s=0.5,
    )

    assert orchestrator.run(duration=1.0) == 1
    assert not marker.exists()
    assert orchestrator.processes == []


def test_the_chain_reaches_the_producer_once_the_consumer_listens(tmp_path: Path) -> None:
    marker = tmp_path / "producer-ran"
    port = _free_port()
    orchestrator = Orchestrator(
        [sys.executable, "-c", _HOLD_PORT.format(port=port)],
        control_cmd=[sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"],
        settle=0.05,
        bind_port=port,
        startup_timeout_s=10.0,
    )

    orchestrator.run(duration=0.1)

    assert marker.is_file()
