"""src/uirapuru_telescope/tests/control/unit/test_skarab_field_controller.py

The field SKARAB controller: it speaks the contract of
``pipelines/python/uirapuru_decimation8_1k.py`` -- payload in, one JSON object
on stdout, the log on stderr, exit 0/1/2 -- and builds the right command for a
local machine or for an ssh host.

The tests never touch a board: the runner is injected, so what is asserted is
the command that would run and the interpretation of what it returned.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json

from uirapuru_control.adapters.field_skarab_controller import (
    CommandResult,
    FieldSkarabController,
    extract_report,
)
from uirapuru_control.config import LauncherConfig, SkarabFieldConfig
from uirapuru_control.domain.models import SkarabConfig

_FIELD = SkarabFieldConfig(
    script="pipelines/python/uirapuru_decimation8_1k.py",
    python="python2.7",
    payload="pipelines/yaml/uirapuru_decimation8_1k.config.yaml",
)
_LOCAL = LauncherConfig(kind="local")
_STATS_REPORT = {
    "script": "uirapuru_decimation8_1k.py",
    "action": "stats",
    "status": "ok",
    "duration_s": 1.5,
    "warnings": ["memory map read from the board"],
    "board": {"host": "10.10.20.101", "embedded_software_version": "3.20.331"},
}


class _FakeRunner:
    """A ``CommandRunner`` that replays canned output and records the argv."""

    def __init__(self, exit_code: int = 0, stdout: str = "{}", stderr: str = "") -> None:
        self.argv: list[str] = []
        self.timeout_s = 0.0
        self.calls = 0
        self._exit_code = exit_code
        self._stdout = stdout
        self._stderr = stderr

    def __call__(self, argv: list[str], *, timeout_s: float) -> CommandResult:
        self.calls += 1
        self.argv = argv
        self.timeout_s = timeout_s
        return CommandResult(tuple(argv), self._exit_code, self._stdout, self._stderr)


def _report(**fields: object) -> str:
    return json.dumps({**_STATS_REPORT, **fields})


# ------------------------------- the parser ---------------------------------


def test_extract_report_skips_the_library_chatter() -> None:
    """The ADC library prints progress before the object; the JSON is not at 0."""
    stdout = "configuring ADC 0\nreading i2c\n" + _report() + "\ntrailing noise\n"
    report = extract_report(stdout)
    assert report["status"] == "ok"
    assert report["board"]["host"] == "10.10.20.101"


def test_extract_report_without_json_is_empty() -> None:
    assert extract_report("no json here at all") == {}


# --------------------------------- commands ---------------------------------


def test_stats_runs_the_script_with_the_payload() -> None:
    runner = _FakeRunner(stdout=_report())
    controller = FieldSkarabController(_FIELD, _LOCAL, runner=runner)

    result = controller.stats()

    assert runner.argv == [
        "python2.7",
        "pipelines/python/uirapuru_decimation8_1k.py",
        "--stats",
        "--payload",
        "pipelines/yaml/uirapuru_decimation8_1k.config.yaml",
    ]
    assert result.ok
    assert result.action == "stats"
    assert result.duration_s == 1.5
    assert result.warnings == ["memory map read from the board"]
    assert result.report["board"]["host"] == "10.10.20.101"


def test_acquire_derives_the_payload_from_the_device_profile() -> None:
    """Without ``[skarab] payload``, the profile is looked up where it lives."""
    settings = _FIELD.model_copy(update={"payload": ""})
    launcher = LauncherConfig(kind="local", profile_dir="/opt/uirapuru/yaml")
    runner = _FakeRunner(stdout=_report(action="acquire"))
    controller = FieldSkarabController(settings, launcher, runner=runner)

    result = controller.acquire(SkarabConfig(profile="first_run_dec8_1k"))

    assert result.ok
    assert runner.argv[-1] == "/opt/uirapuru/yaml/first_run_dec8_1k.config.yaml"
    assert runner.argv[2] == "--acquire"
    assert "--no-upload" not in runner.argv


def test_acquire_without_upload_never_reprograms_the_board() -> None:
    """``upload=False`` becomes the script's ``--no-upload``."""
    runner = _FakeRunner(stdout=_report(action="acquire"))
    controller = FieldSkarabController(_FIELD, _LOCAL, runner=runner)

    result = controller.acquire(SkarabConfig(profile="first_run_dec8_1k", upload=False))

    assert result.ok
    assert runner.argv[-1] == "--no-upload"


def test_only_acquire_carries_the_upload_flag() -> None:
    """``--stats``/``--stop`` never program the board, so they never say it."""
    controller = FieldSkarabController(_FIELD, _LOCAL, runner=_FakeRunner())

    assert "--no-upload" not in controller.command("stats", upload=False)
    assert "--no-upload" not in controller.command("stop", upload=False)


def test_ssh_host_wraps_the_command_in_the_remote_repo() -> None:
    launcher = LauncherConfig(
        kind="ssh",
        host="192.168.10.1",
        user="lbarosi",
        remote_repo="~/uirapuru",
        profile_dir="~/uirapuru/yaml",
    )
    runner = _FakeRunner(stdout=_report())
    controller = FieldSkarabController(
        _FIELD.model_copy(update={"payload": ""}), launcher, runner=runner
    )

    controller.stats()

    assert runner.argv[0] == "ssh"
    # the remote command is handed to ``sh -c`` so ``cd`` and the payload
    # paths are resolved on the acquisition machine, not here
    assert runner.argv[-3] == "sh"
    assert runner.argv[-2] == "-c"
    assert runner.argv[-1].startswith("cd $HOME/uirapuru && ")
    assert "python2.7" in runner.argv[-1]


def test_a_tilde_in_a_remote_path_is_left_expandable() -> None:
    """Quoting the tilde would make ``cd`` look for a literal ``~`` directory."""
    launcher = LauncherConfig(kind="ssh", host="h", remote_repo="/srv/uirapuru")
    runner = _FakeRunner(stdout=_report())
    controller = FieldSkarabController(_FIELD, launcher, runner=runner)

    controller.stats()

    assert runner.argv[-1].startswith("cd /srv/uirapuru && ")
    assert "$" not in runner.argv[-1].split("&&")[0]


def test_timeout_comes_from_the_field_settings() -> None:
    runner = _FakeRunner(stdout=_report())
    settings = _FIELD.model_copy(update={"timeout_s": 42.0})
    FieldSkarabController(settings, _LOCAL, runner=runner).stats()
    assert runner.timeout_s == 42.0


# --------------------------------- outcomes ---------------------------------


def test_configure_returns_the_acquire_boolean() -> None:
    runner = _FakeRunner(stdout=_report(action="acquire"))
    controller = FieldSkarabController(_FIELD, _LOCAL, runner=runner)

    assert controller.configure(SkarabConfig(profile="first_run_dec8_1k")) is True


def test_failure_takes_the_error_from_the_report() -> None:
    stdout = _report(status="error", error="Wishbone timeout at 0xf503c")
    runner = _FakeRunner(exit_code=1, stdout=stdout, stderr="traceback goes here")
    controller = FieldSkarabController(_FIELD, _LOCAL, runner=runner)

    result = controller.stop()

    assert not result.ok
    assert result.status == "error"
    assert result.error == "Wishbone timeout at 0xf503c"
    assert controller.configure(SkarabConfig(profile="x")) is False


def test_invalid_payload_points_at_the_device_profile() -> None:
    """Exit 2 is a configuration error, not a board that misbehaved."""
    runner = _FakeRunner(exit_code=2, stdout="usage: bad payload", stderr="")
    controller = FieldSkarabController(_FIELD, _LOCAL, runner=runner)

    result = controller.acquire(SkarabConfig(profile="first_run_dec8_1k"))

    assert not result.ok
    assert result.error == "invalid payload (exit 2): fix the device profile before retrying"


def test_a_silent_script_is_flagged_even_on_exit_zero() -> None:
    runner = _FakeRunner(exit_code=0, stdout="only progress, no object")
    controller = FieldSkarabController(_FIELD, _LOCAL, runner=runner)

    result = controller.stats()

    assert result.ok  # the exit code is what decides
    assert result.warnings == ["the field script printed no JSON result on stdout"]


def test_missing_script_is_reported_without_running_anything() -> None:
    runner = _FakeRunner()
    settings = _FIELD.model_copy(update={"script": ""})
    controller = FieldSkarabController(settings, _LOCAL, runner=runner)

    result = controller.stats()

    assert not result.ok
    assert result.exit_code == 2
    assert "no SKARAB script configured" in (result.error or "")
    assert runner.calls == 0


def test_acquire_without_a_payload_is_refused_before_running() -> None:
    runner = _FakeRunner()
    settings = _FIELD.model_copy(update={"payload": ""})
    controller = FieldSkarabController(settings, _LOCAL, runner=runner)

    result = controller.acquire(SkarabConfig(profile=""))

    assert not result.ok
    assert "no payload for acquire" in (result.error or "")
    assert runner.calls == 0
