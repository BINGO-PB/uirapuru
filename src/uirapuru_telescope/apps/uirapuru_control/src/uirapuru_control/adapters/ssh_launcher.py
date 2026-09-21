"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/ssh_launcher.py

SSH launcher (Fase 5/6): runs the acquisition on a LAN machine via the system
``ssh`` client (no extra dependency). Fase 5 delivered connectivity checking
(:meth:`SshLauncher.check`) and argument validation; Fase 6 wires the remote
spawn: it pushes the observation metadata over stdin, starts the Uirapuru
orchestrator in the background on the remote host and returns a
:class:`RemoteSshProcess` handle whose ``stop``/``poll``/``kill`` act on the
remote PID over ``ssh``.

The remote machine must run the Uirapuru members installed (uv workspace /
venv); the orchestrator is launched as ``python -m
uirapuru_orchestrator.uirapuru_orchestrator``. Real SKARAB hardware (py2.7
``casperfpga`` on the LAN machine) is exercised in the hardware phase
(Fase 8b).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import shlex
import subprocess
import time
from pathlib import Path

from uirapuru_control.application.launch import build_orchestrator_args
from uirapuru_control.domain.models import AcquisitionSpec
from uirapuru_control.ports.launcher import LaunchedProcess


def _ssh_base(host: str, user: str = "", identity_file: str = "") -> list[str]:
    base = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
    if identity_file:
        base += ["-i", identity_file]
    target = f"{user}@{host}" if user else host
    base.append(target)
    return base


class SshLauncher:
    """Starts/stops the acquisition on a remote host over ``ssh``."""

    def __init__(
        self,
        *,
        host: str,
        user: str = "",
        identity_file: str = "",
        remote_repo: str | Path = "",
        remote_python: str = "python3",
        acquire_python: str | None = None,
        record_python: str = "python3",
        connect_timeout_s: float = 10.0,
        simulate: bool = True,
    ) -> None:
        if not host:
            raise ValueError("an ssh host is required")
        self._host = host
        self._user = user
        self._identity_file = identity_file
        self._remote_repo = Path(remote_repo) if remote_repo else None
        self._remote_python = remote_python
        # the interpreter of the *board* child: the field venv for a real run,
        # and the remote's own Python 3 for a simulated one
        self._acquire_python = acquire_python or "python3"
        self._record_python = record_python
        self._timeout_s = connect_timeout_s
        self._simulate = simulate

    def _base(self) -> list[str]:
        return _ssh_base(self._host, self._user, self._identity_file)

    def _run_remote(
        self, argv: list[str], *, timeout_s: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run ``argv`` on the remote host; raise on ssh/OS/timeout failure."""
        command = self._base() + argv
        try:
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout_s or self._timeout_s,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"ssh command failed: {exc}") from exc

    def check(self, timeout_s: float = 10.0) -> bool:
        """Return whether the remote host answers ``ssh ... true``."""
        try:
            result = self._run_remote(["true"], timeout_s=timeout_s)
        except RuntimeError:
            return False
        return result.returncode == 0

    def _metadata_path(self, spec: AcquisitionSpec) -> str:
        """Remote path of the metadata JSON next to the output file."""
        return f"{spec.output_path}.metadata.json"

    def build_remote_command(self, spec: AcquisitionSpec) -> list[str]:
        """Build the argv the remote host runs (orchestrator, simulate)."""
        return build_orchestrator_args(
            spec,
            python=self._remote_python,
            metadata_path=Path(self._metadata_path(spec)),
            simulate=self._simulate,
            acquire_python=self._acquire_python,
            record_python=self._record_python,
        )

    def _push_metadata(self, spec: AcquisitionSpec) -> None:
        """Transfer the observation metadata JSON to the remote host."""
        remote_path = self._metadata_path(spec)
        command = self._base() + ["sh", "-c", f"cat > {shlex.quote(remote_path)}"]
        try:
            result = subprocess.run(
                command,
                input=json.dumps(spec.metadata or {}),
                capture_output=True,
                text=True,
                timeout=self._timeout_s,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"metadata transfer failed: {exc}") from exc
        if result.returncode != 0:
            message = result.stderr.strip() or "unknown ssh error"
            raise RuntimeError(f"metadata transfer failed: {message}")

    def spawn(self, spec: AcquisitionSpec) -> LaunchedProcess:
        """Start the observation on the remote host in the background.

        The metadata JSON is pushed first, then the orchestrator is launched
        as a module (``python -m``) with ``nohup`` and its remote PID is
        captured for ``stop``/``poll``/``kill``.
        """
        if not self.check(timeout_s=self._timeout_s):
            raise RuntimeError(f"ssh target is not reachable: {self._host}")
        self._push_metadata(spec)
        argv = self.build_remote_command(spec)
        log = f"{spec.output_path}.remote.log"
        shell = " ".join(shlex.quote(part) for part in argv)
        launch = f"nohup {shell} >{shlex.quote(log)} 2>&1 & echo $!"
        result = self._run_remote([launch])
        if result.returncode != 0:
            message = result.stderr.strip() or "unknown ssh error"
            raise RuntimeError(f"remote spawn failed: {message}")
        stdout = result.stdout.strip()
        if not stdout:
            raise RuntimeError("remote spawn returned no PID")
        pid = int(stdout.splitlines()[-1])
        return RemoteSshProcess(self, pid)


class RemoteSshProcess:
    """A :class:`LaunchedProcess` handle over a remote background process."""

    def __init__(self, launcher: SshLauncher, pid: int) -> None:
        self._launcher = launcher
        self._pid = pid
        self._exit_code: int | None = None

    def poll(self) -> int | None:
        """Return ``0`` once the remote process is gone, else ``None``."""
        if self._exit_code is not None:
            return self._exit_code
        try:
            result = self._launcher._run_remote(["kill", "-0", str(self._pid)], timeout_s=5)
        except RuntimeError:
            self._exit_code = 0
            return self._exit_code
        if result.returncode != 0:
            # no such process -> the remote process exited
            self._exit_code = 0
        return self._exit_code

    def stop(self, timeout_s: float) -> None:
        """Send SIGTERM remotely; force-kill if it does not exit in time."""
        try:
            self._launcher._run_remote(["kill", "-TERM", str(self._pid)], timeout_s=5)
        except RuntimeError:
            return
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.poll() is not None:
                return
            time.sleep(0.2)
        self.kill()

    def kill(self) -> None:
        """Force-kill the remote process (SIGKILL)."""
        try:
            self._launcher._run_remote(["kill", "-KILL", str(self._pid)], timeout_s=5)
        except RuntimeError:
            pass
        self._exit_code = 0
