"""src/uirapuru_telescope/tests/control/unit/test_control_cli.py

Typer CLI for uirapuru_control: ``--help`` lists the commands, ``run --dry-run``
resolves and prints the configuration, ``run`` requires an observation plan
(Fase 6) and ``status`` (Fase 7) reports the persisted control state with safe
recovery (``--abort`` for an interrupted session).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import re
from pathlib import Path

from typer.testing import CliRunner

from uirapuru_control.adapters.json_state import JsonStateStore
from uirapuru_control.cli.main import app
from uirapuru_control.domain.states import ControlState

_runner = CliRunner()
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _visible(text: str) -> str:
    """Return ``text`` without ANSI styling.

    Errors are rendered by rich, which colors tokens such as ``--plan`` and
    splits them with escape codes whenever color is enabled (CI enables it,
    a plain local run does not) — so a raw ``in`` check on the output is not
    portable.
    """
    return _ANSI_RE.sub("", text)


def _compact(text: str) -> str:
    """``text`` without styling or whitespace (wrapping-insensitive match)."""
    return "".join(_visible(text).split())


def _status_plan(tmp_path: Path) -> tuple[Path, Path]:
    """Return ``(plan, state)`` with the state file under ``tmp_path``."""
    plan = tmp_path / "observation.toml"
    state = tmp_path / "state.json"
    plan.write_text(f'[control]\nstate_path = "{state}"\n')
    return plan, state


def test_cli_help_lists_commands() -> None:
    result = _runner.invoke(app, ["--help"])
    assert result.exit_code == 0, result.output
    assert "uirapuru_control" in result.output
    for name in ("run", "status", "check-remote"):
        assert name in result.output


def test_cli_run_dry_run_prints_resolved_config(example_plan: Path) -> None:
    result = _runner.invoke(app, ["run", "--plan", str(example_plan), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert '"metrics"' in result.output
    assert '"port": 9100' in result.output
    assert '"kind": "unix"' in result.output


def test_cli_run_dry_run_uses_plan_defaults(write_plan) -> None:
    # a plan that omits the control-plane sections gets their defaults
    plan = write_plan('[session]\nname = "minimal"\n')
    result = _runner.invoke(app, ["run", "--plan", str(plan), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert '"launcher"' in result.output
    assert '"kind": "local"' in result.output


def test_cli_run_without_plan_requires_plan() -> None:
    # the settings come from the plan, so a run without one must fail with a
    # clear usage error instead of silently using defaults
    result = _runner.invoke(app, ["run"])
    assert result.exit_code != 0
    # the option name is styled by rich (splitting it with escape codes) when
    # color is on, which is exactly what happens in CI
    assert "--plan" in _compact(result.output)


def test_cli_run_with_missing_plan_file_fails(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.toml"
    result = _runner.invoke(app, ["run", "--plan", str(missing)])
    assert result.exit_code != 0


def test_cli_status_no_state_is_idle(tmp_path: Path) -> None:
    plan, _state = _status_plan(tmp_path)
    result = _runner.invoke(app, ["status", "--plan", str(plan)])
    assert result.exit_code == 0, result.output
    assert "no persisted state" in result.output


def test_cli_status_prints_terminal_state(tmp_path: Path) -> None:
    plan, state = _status_plan(tmp_path)
    JsonStateStore(state).save(state=ControlState.COMPLETED, observation="obs-1")
    result = _runner.invoke(app, ["status", "--plan", str(plan)])
    assert result.exit_code == 0, result.output
    assert '"state": "completed"' in result.output


def test_cli_status_interrupted_reports_and_abort(tmp_path: Path) -> None:
    plan, state = _status_plan(tmp_path)
    JsonStateStore(state).save(state=ControlState.ACQUIRING, observation="obs-1")

    # interrupted (non-terminal) state is reported with a non-zero exit
    result = _runner.invoke(app, ["status", "--plan", str(plan)])
    assert result.exit_code != 0
    assert "interrupted" in result.output
    assert '"state": "acquiring"' in result.output

    # --abort recovers consistently, marking the session aborted
    aborted = _runner.invoke(app, ["status", "--plan", str(plan), "--abort"])
    assert aborted.exit_code == 0, aborted.output
    record = JsonStateStore(state).load()
    assert record is not None
    assert record["state"] == "aborted"

    # a terminal state is reported cleanly (exit 0)
    final = _runner.invoke(app, ["status", "--plan", str(plan)])
    assert final.exit_code == 0, final.output


def test_cli_status_abort_on_terminal_is_noop(tmp_path: Path) -> None:
    plan, state = _status_plan(tmp_path)
    JsonStateStore(state).save(state=ControlState.COMPLETED, observation="obs-1")
    result = _runner.invoke(app, ["status", "--plan", str(plan), "--abort"])
    assert result.exit_code == 0, result.output
    assert "nothing to abort" in result.output


def test_cli_check_remote_local_is_noop(example_plan: Path) -> None:
    result = _runner.invoke(app, ["check-remote", "--plan", str(example_plan)])
    assert result.exit_code == 0, result.output
    assert "local" in result.output


def test_cli_check_remote_ssh_requires_host(write_plan) -> None:
    plan = write_plan('[launcher]\nkind = "ssh"\n')
    result = _runner.invoke(app, ["check-remote", "--plan", str(plan)])
    assert result.exit_code != 0
    assert "requires launcher.host" in _visible(result.output)
