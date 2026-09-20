"""src/uirapuru_telescope/tests/control/unit/test_control_config.py

Configuration layer of uirapuru_control: the control-plane settings *are* the
``control``/``scheduler``/``launcher``/``metrics``/``telemetry`` sections of
``observation.toml``. A plan that omits a section gets its defaults, and both
unknown keys and sections that moved out are rejected with a pointer to the
replacement.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

import pytest
import tomllib
from pydantic import ValidationError

from uirapuru_control.config import Settings
from uirapuru_control.domain.plan import load_observation_plan, parse_observation_plan

_PARTIAL = """\
[control]
verbose = true

[scheduler]
poll_interval_s = 2.0

[launcher]
kind = "ssh"
host = "acq-01.lan"

[metrics]
port = 9200

[telemetry]
socket_path = "/tmp/ctl.sock"
"""


def test_defaults_apply_when_the_plan_omits_the_sections() -> None:
    settings = parse_observation_plan({}).settings()
    assert settings.control.verbose is False
    assert settings.scheduler.poll_interval_s == 0.5
    assert settings.scheduler.stop_timeout_s == 30.0
    assert settings.launcher.kind == "local"
    assert settings.metrics.host == "127.0.0.1"
    assert settings.metrics.port == 9100
    assert settings.telemetry.kind == "unix"
    assert isinstance(settings, Settings)


def test_plan_sections_configure_the_control_plane() -> None:
    settings = parse_observation_plan(tomllib.loads(_PARTIAL)).settings()
    assert settings.control.verbose is True
    assert settings.scheduler.poll_interval_s == 2.0
    assert settings.launcher.kind == "ssh"
    assert settings.launcher.host == "acq-01.lan"
    # sections absent from the plan keep their defaults
    assert settings.scheduler.stop_timeout_s == 30.0
    assert settings.metrics.host == "127.0.0.1"
    assert settings.metrics.port == 9200
    assert settings.telemetry.kind == "unix"
    assert settings.telemetry.socket_path == "/tmp/ctl.sock"


def test_unknown_section_rejected() -> None:
    with pytest.raises(ValueError):
        parse_observation_plan({"bogus": {"x": 1}})


def test_unknown_key_rejected() -> None:
    with pytest.raises(ValidationError):
        parse_observation_plan({"metrics": {"port": 9200, "bogus": 1}})


def test_invalid_enum_rejected() -> None:
    with pytest.raises(ValidationError):
        parse_observation_plan({"launcher": {"kind": "ftp"}})


def test_removed_sections_point_at_their_replacement() -> None:
    with pytest.raises(ValueError, match="launcher"):
        parse_observation_plan({"hosts": {"skarab_controller": {}}})
    with pytest.raises(ValueError, match="device profile"):
        parse_observation_plan({"devices": {"skarab_01": {}}})


def test_example_plan_is_the_single_source_of_truth(example_plan: Path) -> None:
    settings = load_observation_plan(example_plan).settings()
    assert settings.launcher.kind == "local"
    assert settings.launcher.controller_software.endswith("uirapuru_skarab_control.py")
    assert settings.launcher.docker is True
    assert settings.metrics.port == 9100
    assert settings.telemetry.kind == "unix"
