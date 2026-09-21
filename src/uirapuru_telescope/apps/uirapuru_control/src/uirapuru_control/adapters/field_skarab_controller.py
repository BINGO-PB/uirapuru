"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/field_skarab_controller.py

The real SKARAB controller: it drives the board through the **field contract**.

The contract is the one documented by ``pipelines/python/uirapuru_decimation8_1k.py``
-- the script validated on the board on 2026-09-20: a payload (JSON or YAML) on
input, one JSON object on stdout, the human log on stderr, and the exit codes
``0`` (ok), ``1`` (execution failure) and ``2`` (invalid payload).

The control plane does not reimplement any of it. It names the script, the
interpreter that has ``casperfpga`` and the payload, runs them -- locally, or on
the machine that is on the 40GbE network, per :class:`LauncherConfig` -- and
reads the result back. That is what keeps a single implementation of "talk to
the board" in the repository, and it is why this adapter works unchanged
against the board, against a fake script or against an ``ssh`` host.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

# One definition of the ssh command shape for the whole application.
from uirapuru_control.adapters.ssh_launcher import _ssh_base
from uirapuru_control.config import LauncherConfig, SkarabFieldConfig
from uirapuru_control.domain.models import SkarabConfig, SkarabOperationResult

FieldAction = Literal["acquire", "stop", "stats"]

#: how the field script spells each action on its command line
_ACTION_FLAG: dict[str, str] = {"acquire": "--acquire", "stop": "--stop", "stats": "--stats"}

#: exit code the field script uses for an invalid payload (not a hardware error)
_EXIT_INVALID_PAYLOAD = 2


@dataclass(frozen=True)
class CommandResult:
    """What one field-script invocation produced."""

    argv: tuple[str, ...]
    exit_code: int
    stdout: str
    stderr: str


class CommandRunner(Protocol):
    """Runs a command and returns its streams (replaced in the tests)."""

    def __call__(self, argv: list[str], *, timeout_s: float) -> CommandResult: ...


def _text(value: object) -> str:
    """Coerce captured output (``str`` or ``bytes``) into text."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def run_command(argv: list[str], *, timeout_s: float) -> CommandResult:
    """Run ``argv`` capturing both streams; a bad exit code is not an error."""
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout_s, check=False
        )
    except subprocess.TimeoutExpired as exc:
        return CommandResult(tuple(argv), 124, _text(exc.stdout), f"timed out after {timeout_s:g}s")
    except OSError as exc:
        return CommandResult(tuple(argv), 127, "", str(exc))
    return CommandResult(tuple(argv), completed.returncode, completed.stdout, completed.stderr)


def extract_report(stdout: str) -> dict[str, Any]:
    """Return the JSON object the field script printed on stdout.

    The object is not at byte 0: the ADC library prints progress on stdout
    before it. Scan for the first ``{`` that decodes as a whole object, so a
    chatty library cannot turn a good run into a parse error.
    """
    decoder = json.JSONDecoder()
    start = stdout.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(stdout, start)
        except ValueError:
            start = stdout.find("{", start + 1)
            continue
        if isinstance(value, dict):
            return value
        start = stdout.find("{", start + 1)
    return {}


def _warnings(report: dict[str, Any]) -> list[str]:
    """Lift the script's ``warnings`` list into strings."""
    raw = report.get("warnings")
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw]


def _failure_text(report: dict[str, Any], result: CommandResult) -> str:
    """Explain a failed operation, in the order the operator can act on it."""
    error = report.get("error")
    if isinstance(error, str) and error:
        return error
    if result.exit_code == _EXIT_INVALID_PAYLOAD:
        return "invalid payload (exit 2): fix the device profile before retrying"
    lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
    if lines:
        return lines[-1]
    return f"exit {result.exit_code}"


def _remote_dir(path: str) -> str:
    """Shell-safe form of a remote directory, expanding a leading ``~``.

    ``shlex.quote('~/x')`` freezes the tilde: inside quotes the shell never
    expands it, so the ``cd`` would look for a directory literally named
    ``~``. ``$HOME`` is left outside the quotes on purpose -- the shell
    concatenates the parts, so the path still expands on the remote host.
    """
    if path.startswith("~"):
        return "$HOME" + shlex.quote(path[1:])
    return shlex.quote(path)


class FieldSkarabController:
    """Implements the SKARAB controller port over the field contract."""

    def __init__(
        self,
        settings: SkarabFieldConfig,
        launcher: LauncherConfig,
        *,
        runner: CommandRunner | None = None,
    ) -> None:
        self._settings = settings
        self._launcher = launcher
        self._runner: CommandRunner = runner or run_command

    # ------------------------------ the port --------------------------------
    def acquire(self, config: SkarabConfig) -> SkarabOperationResult:
        """Configure the board and enunciate the stream (the field ``--acquire``)."""
        return self.operate("acquire", profile=config.profile, upload=config.upload)

    def configure(self, config: SkarabConfig) -> bool:
        """Scheduler-facing shorthand: :meth:`acquire` as a boolean."""
        return self.acquire(config).ok

    def stop(self) -> SkarabOperationResult:
        """Disable the ADC data output; never reprograms the board."""
        return self.operate("stop")

    def stats(self) -> SkarabOperationResult:
        """Read-only ping of the board: identity, links and running design."""
        return self.operate("stats")

    # --------------------------- the contract -------------------------------
    def operate(
        self, action: FieldAction, *, profile: str = "", upload: bool = True
    ) -> SkarabOperationResult:
        """Run one field operation and return its parsed result.

        A failure comes back as a result, not as an exception: a board that does
        not answer is an outcome the operator has to see, exactly as the script
        reports it. ``upload`` is the plan's ``[acquisition] upload_fpg``: it
        decides whether ``--acquire`` programs the FPGA or drives the design
        already loaded.
        """
        problem = self.preflight(action, profile)
        if problem is not None:
            # the field contract reports a configuration problem as exit 2:
            # it is not a hardware failure and it must not look like one
            return SkarabOperationResult(
                action=action,
                ok=False,
                status="error",
                exit_code=_EXIT_INVALID_PAYLOAD,
                error=problem,
            )
        result = self._runner(
            self.command(action, profile, upload=upload), timeout_s=self._settings.timeout_s
        )
        report = extract_report(result.stdout)
        warnings = _warnings(report)
        if not report:
            warnings.append("the field script printed no JSON result on stdout")
        raw_status = report.get("status")
        status = raw_status if isinstance(raw_status, str) else ""
        ok = result.exit_code == 0 and status in ("", "ok")
        raw_duration = report.get("duration_s")
        return SkarabOperationResult(
            action=action,
            ok=ok,
            status=status or ("ok" if ok else "error"),
            exit_code=result.exit_code,
            error=None if ok else _failure_text(report, result),
            duration_s=float(raw_duration) if isinstance(raw_duration, int | float) else None,
            warnings=warnings,
            report=report,
        )

    def preflight(self, action: FieldAction, profile: str = "") -> str | None:
        """Return why the operation cannot be attempted, or ``None``.

        The checks are deliberately about *configuration*, not about the board:
        whether the board answers is what the operation itself reports.
        """
        if not self._settings.script:
            return "no SKARAB script configured: set [skarab] script/python, or run with --simulate"
        if not self._settings.python:
            return "no SKARAB interpreter configured: set [skarab] python (the one with casperfpga)"
        if action == "acquire" and not self.payload(profile):
            return "no payload for acquire: set [skarab] payload or [launcher] profile_dir"
        return None

    def payload(self, profile: str = "") -> str:
        """Resolve the payload handed to the script (``--payload``).

        The explicit ``[skarab] payload`` wins; otherwise the device profile is
        looked up where the machine that runs the board software keeps it:
        ``<launcher.profile_dir>/<device_profile>.config.yaml``.
        """
        if self._settings.payload:
            return self._settings.payload
        if not profile or not self._launcher.profile_dir:
            return ""
        return str(Path(self._launcher.profile_dir) / f"{profile}.config.yaml")

    def command(self, action: FieldAction, profile: str = "", *, upload: bool = True) -> list[str]:
        """Build the argv: local when the board software runs here, else ssh."""
        argv = [self._settings.python, self._settings.script, _ACTION_FLAG[action]]
        payload = self.payload(profile)
        if payload:
            argv += ["--payload", payload]
        if action == "acquire" and not upload:
            # the design is already loaded: never reprogram the FPGA
            argv.append("--no-upload")
        if self._launcher.kind != "ssh" or not self._launcher.host:
            return argv
        shell = " ".join(shlex.quote(part) for part in argv)
        if self._launcher.remote_repo:
            shell = f"cd {_remote_dir(self._launcher.remote_repo)} && {shell}"
        base = _ssh_base(self._launcher.host, self._launcher.user, self._launcher.identity_file)
        return [*base, "sh", "-c", shell]
