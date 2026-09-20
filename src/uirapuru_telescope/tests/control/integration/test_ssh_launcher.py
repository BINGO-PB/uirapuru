"""src/uirapuru_telescope/tests/control/integration/test_ssh_launcher.py

SSH launcher (Fase 5/6): argument validation, remote-command building and
connectivity check over the system ``ssh`` client (skipped when ``ssh
localhost`` is unavailable). The remote process lifecycle (poll/stop/kill
over ``ssh``) is exercised against ``localhost`` when available; spawning a
real remote observation requires a reachable LAN acquisition machine.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import shutil
import subprocess
import time

import pytest

from uirapuru_control.adapters.ssh_launcher import RemoteSshProcess, SshLauncher
from uirapuru_control.domain.models import ObservationRequest, build_acquisition_spec


def _ssh_localhost_ok() -> bool:
    if shutil.which("ssh") is None:
        return False
    try:
        result = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "localhost", "true"],
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _launcher(host: str = "skarab-acq.invalid", **kwargs: object) -> SshLauncher:
    return SshLauncher(
        host=host,
        user="bingo",
        identity_file="/home/bingo/.ssh/id_ed25519",
        remote_repo="/srv/bingo-sdhdf",
        remote_python="python3.11",
        acquire_python="py2.7",
        record_python="python3.11",
        **kwargs,
    )


def test_ssh_requires_host() -> None:
    with pytest.raises(ValueError):
        SshLauncher(host="")


def test_build_remote_command() -> None:
    """The remote argv runs the orchestrator as an installed module."""
    launcher = _launcher()
    spec = build_acquisition_spec(
        ObservationRequest(name="r", duration_s=3.0, nchannels=64, mode="bram"),
        output_path="/srv/data/r.hdf",
    )
    command = launcher.build_remote_command(spec)
    assert command[:3] == [
        "python3.11",
        "-m",
        "uirapuru_orchestrator.uirapuru_orchestrator",
    ]
    assert "--simulate" in command
    assert "--mode" in command and "bram" in command
    assert "--output" in command and "/srv/data/r.hdf" in command
    assert "--metadata" in command and "/srv/data/r.hdf.metadata.json" in command
    assert "--acquire-python" in command and "py2.7" in command
    assert "--record-python" in command and "python3.11" in command


def test_remote_command_does_not_require_remote_repo() -> None:
    """The module-based command needs no repo checkout path."""
    launcher = SshLauncher(host="skarab-acq.invalid")
    spec = build_acquisition_spec(ObservationRequest(name="x"), output_path="/tmp/x.hdf")
    command = launcher.build_remote_command(spec)
    assert command[:3] == ["python3", "-m", "uirapuru_orchestrator.uirapuru_orchestrator"]


@pytest.mark.skipif(not _ssh_localhost_ok(), reason="ssh localhost is not available")
def test_ssh_check_reachable_localhost() -> None:
    assert SshLauncher(host="localhost").check(timeout_s=5)


def test_ssh_check_unreachable_host() -> None:
    # unreachable host with a short timeout must fail cleanly (no exception)
    assert SshLauncher(host="192.0.2.1").check(timeout_s=1) is False


def test_ssh_spawn_unreachable_fails_fast() -> None:
    """Timeout gate (Fase 7): spawning against an unreachable host fails in a
    configurable time instead of hanging."""
    launcher = SshLauncher(host="192.0.2.1", remote_repo="/srv/bingo", connect_timeout_s=1)
    spec = build_acquisition_spec(ObservationRequest(name="x"), output_path="/tmp/x.hdf")
    started = time.monotonic()
    with pytest.raises(RuntimeError):
        launcher.spawn(spec)
    assert time.monotonic() - started < 15


@pytest.mark.skipif(not _ssh_localhost_ok(), reason="ssh localhost is not available")
def test_ssh_remote_process_lifecycle() -> None:
    """poll/stop/kill act on a background process started over ssh."""
    launcher = SshLauncher(host="localhost")
    result = launcher._run_remote(["nohup sleep 30 >/dev/null 2>&1 & echo $!"])
    assert result.returncode == 0, result.stderr
    pid = int(result.stdout.strip().splitlines()[-1])
    process = RemoteSshProcess(launcher, pid)
    try:
        assert process.poll() is None  # alive remotely
        process.stop(timeout_s=10.0)
        assert process.poll() is not None  # gone
    finally:
        process.kill()
