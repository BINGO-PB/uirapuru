"""src/uirapuru_telescope/tests/control/unit/test_control_factory.py

Composition root (Fase 6): :func:`uirapuru_control.factory.build_control_stack`
wires real adapters behind the scheduler according to the resolved Settings —
a local ``uirapuru_orchestrator`` launcher by default and an SSH launcher when
``launcher.kind = "ssh"``.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_control.adapters.field_skarab_controller import FieldSkarabController
from uirapuru_control.adapters.http_metrics import HttpMetricsServer
from uirapuru_control.adapters.local_launcher import OrchestratorLocalLauncher
from uirapuru_control.adapters.simulated_controller import SimulatedSkarabController
from uirapuru_control.adapters.ssh_launcher import SshLauncher
from uirapuru_control.application.scheduler import Scheduler
from uirapuru_control.domain.plan import parse_observation_plan
from uirapuru_control.factory import build_control_stack, build_skarab_controller


def test_factory_local_kind_wires_local_orchestrator_launcher() -> None:
    settings = parse_observation_plan({"launcher": {"kind": "local"}}).settings()
    stack = build_control_stack(settings)
    assert isinstance(stack.scheduler, Scheduler)
    assert isinstance(stack.metrics_server, HttpMetricsServer)
    assert isinstance(stack.scheduler._launcher, OrchestratorLocalLauncher)


def test_factory_ssh_kind_wires_ssh_launcher() -> None:
    settings = parse_observation_plan(
        {
            "launcher": {
                "kind": "ssh",
                "host": "skarab-acq",
                "user": "bingo",
                "remote_repo": "/srv/bingo-sdhdf",
            }
        }
    ).settings()
    stack = build_control_stack(settings)
    assert isinstance(stack.scheduler._launcher, SshLauncher)


def test_factory_selects_the_controller_for_the_run() -> None:
    """Simulated runs never contact the board; field runs speak the contract."""
    settings = parse_observation_plan({"launcher": {"kind": "local"}}).settings()
    assert isinstance(build_skarab_controller(settings, simulate=True), SimulatedSkarabController)
    field = build_skarab_controller(settings, simulate=False)
    assert isinstance(field, FieldSkarabController)


def test_control_stack_uses_the_same_controller_choice() -> None:
    """The stack keeps the scheduler and the CLI looking at one wiring."""
    settings = parse_observation_plan({"launcher": {"kind": "local"}}).settings()
    assert isinstance(
        build_control_stack(settings, simulate=True).scheduler._controller,
        SimulatedSkarabController,
    )
    assert isinstance(
        build_control_stack(settings, simulate=False).scheduler._controller,
        FieldSkarabController,
    )


def test_the_plan_field_interpreter_drives_the_board_child() -> None:
    """``[skarab] python`` (the py2.7 venv with casperfpga) drives the board.

    The launcher's own default is a guess; the plan names the interpreter that
    has ``casperfpga``. With the wrong one the control child dies with
    ``ModuleNotFoundError`` and the session only records because the board
    happened to be configured already (ADR-0012, the rehearsal of 2026-09-21).
    """
    settings = parse_observation_plan(
        {
            "launcher": {"kind": "local"},
            "skarab": {"python": "/opt/field/venv/bin/python"},
        }
    ).settings()

    field = build_control_stack(settings, simulate=False).scheduler._launcher
    assert field._acquire_python == "/opt/field/venv/bin/python"  # type: ignore[attr-defined]

    # a simulated run drives the fake controller, which is Python 3 code: it
    # keeps the orchestrator's own interpreter instead of the field venv
    simulated = build_control_stack(settings, simulate=True).scheduler._launcher
    assert simulated._acquire_python is None  # type: ignore[attr-defined]
