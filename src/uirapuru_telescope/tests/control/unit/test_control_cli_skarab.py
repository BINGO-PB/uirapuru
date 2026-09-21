"""src/uirapuru_telescope/tests/control/unit/test_control_cli_skarab.py

The ``skarab`` command group of the control CLI: the four field operations the
operator drives by hand, and how they behave when the plan does not describe a
board yet.

The tests use ``--simulate`` (no hardware) or ``--dry-run`` (print the command
that would run), so they assert the wiring, never the board.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from typer.testing import CliRunner

from uirapuru_control.cli.main import app

_runner = CliRunner()


def test_skarab_help_lists_the_four_operations() -> None:
    result = _runner.invoke(app, ["skarab", "--help"])
    assert result.exit_code == 0, result.output
    for name in ("stats", "acquire", "stop", "session"):
        assert name in result.output


def test_skarab_stats_simulated_reports_the_loopback_board(example_plan: Path) -> None:
    result = _runner.invoke(app, ["skarab", "stats", "--plan", str(example_plan), "--simulate"])
    assert result.exit_code == 0, result.output
    assert "stats: ok" in result.output
    assert "simulated" in result.output


def test_skarab_stats_json_prints_the_whole_report(example_plan: Path) -> None:
    result = _runner.invoke(
        app, ["skarab", "stats", "--plan", str(example_plan), "--simulate", "--json"]
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["action"] == "stats"
    assert report["script"] == "simulated"


def test_skarab_stats_without_field_configuration_exits_two(
    write_plan: Callable[[str], Path],
) -> None:
    """A plan that names no script/interpreter cannot reach a board.

    The failure is a configuration one, so it exits 2 -- the same code the
    field contract uses for an unusable request -- and it says what to set.
    """
    plan = write_plan('[session]\nname = "no-field"\n')
    result = _runner.invoke(app, ["skarab", "stats", "--plan", str(plan)])
    assert result.exit_code == 2, result.output
    assert "[skarab]" in result.output


def test_skarab_acquire_simulated_succeeds(example_plan: Path) -> None:
    result = _runner.invoke(app, ["skarab", "acquire", "--plan", str(example_plan), "--simulate"])
    assert result.exit_code == 0, result.output
    assert "acquire: ok" in result.output


def test_skarab_acquire_dry_run_prints_the_command_and_the_problem(example_plan: Path) -> None:
    """``--dry-run`` shows the argv and the payload path without running it."""
    result = _runner.invoke(app, ["skarab", "acquire", "--plan", str(example_plan), "--dry-run"])
    assert result.exit_code == 2, result.output
    payload = json.loads(result.output)
    assert payload["profile"] == "uirapuru_decimation8_1k"
    assert payload["payload"] == ""
    assert payload["problem"]


def test_skarab_stop_simulated_succeeds(example_plan: Path) -> None:
    result = _runner.invoke(app, ["skarab", "stop", "--plan", str(example_plan), "--simulate"])
    assert result.exit_code == 0, result.output
    assert "stop: ok" in result.output
