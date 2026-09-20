"""src/uirapuru_telescope/tests/control/unit/test_control_factory.py

Composition root (Fase 6): :func:`uirapuru_control.factory.build_control_stack`
wires real adapters behind the scheduler according to the resolved Settings —
a local ``uirapuru_orchestrator`` launcher by default and an SSH launcher when
``launcher.kind = "ssh"``.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_control.adapters.http_metrics import HttpMetricsServer
from uirapuru_control.adapters.local_launcher import OrchestratorLocalLauncher
from uirapuru_control.adapters.ssh_launcher import SshLauncher
from uirapuru_control.application.scheduler import Scheduler
from uirapuru_control.domain.plan import parse_observation_plan
from uirapuru_control.factory import build_control_stack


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
