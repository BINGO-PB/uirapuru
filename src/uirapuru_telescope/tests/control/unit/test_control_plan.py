"""src/uirapuru_telescope/tests/control/unit/test_control_plan.py

Unified observation plan: ``examples/observation.toml`` is the single source of
truth (session, acquisition, control-plane runtime, observation series,
metadata). The hardware is *not* in the plan -- it is named through
``[acquisition] device_profile`` and resolved from the profile YAML at launch.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from uirapuru_control.domain.models import build_acquisition_spec
from uirapuru_control.domain.plan import (
    build_observation_requests,
    load_observation_plan,
    parse_observation_plan,
)


def test_example_plan_loads(workspace_root: Path) -> None:
    plan = load_observation_plan(workspace_root / "examples" / "observation.toml")

    assert plan.version == "1.0"
    assert plan.session.name == "uirapuru_first_light"

    acquisition = plan.acquisition
    assert acquisition.device_profile == "uirapuru_decimation8_1k"
    assert acquisition.device == "skarab_01"
    assert acquisition.source == "bram"
    assert acquisition.spead_port == 9999
    assert acquisition.upload_fpg is True

    # the control-plane runtime is part of the same file
    assert plan.launcher.kind == "local"
    assert plan.launcher.host == "192.168.10.1"
    assert plan.scheduler.poll_interval_s == 0.5

    assert len(plan.observations) == 2
    first = plan.observations[0]
    assert first.name == "uirapuru_first_light_01"
    assert first.duration_s == 3600.0
    assert first.mezzanine.decimation == 8
    assert first.mezzanine.n_fft == 4096
    assert len(first.channels) == 3
    assert first.channels[0].centre_frequency_mhz == 980.0


def test_build_requests_from_plan(workspace_root: Path) -> None:
    plan = load_observation_plan(workspace_root / "examples" / "observation.toml")
    requests = build_observation_requests(plan)

    assert len(requests) == 2
    first = requests[0]
    assert first.name == "uirapuru_first_light_01"
    assert first.duration_s == 3600.0
    assert first.mode == "bram"
    assert first.spead_port == 9999
    assert first.spead_host == "127.0.0.1"
    assert first.upload_fpg is True
    # the board the run is linked to in the catalog is the plan's device
    assert first.backend == "skarab_01"
    # the hardware is resolved from the profile at launch time, not here:
    # the request carries only which profile to use
    assert first.skarab.profile == "uirapuru_decimation8_1k"
    assert first.skarab.fpg == ""
    assert first.skarab.registers == {}
    # `upload_fpg` is what decides whether the field script programs the FPGA,
    # so it travels with the profile name
    assert first.skarab.upload is True
    # context carried in metadata (the example plan has no [metadata] block)
    assert first.metadata["acquisition"]["device"] == "skarab_01"
    assert first.metadata["mezzanine"]["n_fft"] == 4096
    assert len(first.metadata["channels"]) == 3


def test_removed_sections_are_rejected_with_guidance() -> None:
    with pytest.raises(ValueError, match="launcher"):
        parse_observation_plan({"hosts": {"skarab_controller": {"ip": "10.0.0.1"}}})
    with pytest.raises(ValueError, match="device profile"):
        parse_observation_plan({"devices": {"skarab_01": {"bitstream": "x.fpg"}}})


def test_parse_unknown_top_level_rejected() -> None:
    with pytest.raises(ValueError):
        parse_observation_plan({"bogus": 1})


def test_parse_unknown_acquisition_field_rejected() -> None:
    with pytest.raises(ValidationError):
        parse_observation_plan({"acquisition": {"not_a_field": 1}})


def test_parse_empty_plan() -> None:
    plan = parse_observation_plan({})
    assert plan.version == "1.0"
    assert plan.acquisition.device_profile == "uirapuru_decimation8_1k"
    assert plan.observations == ()
    assert build_observation_requests(plan) == []


def test_parse_skarab_field_section() -> None:
    """``[skarab]`` names how the field contract is reached, not the hardware."""
    plan = parse_observation_plan(
        {
            "skarab": {
                "script": "pipelines/python/uirapuru_decimation8_1k.py",
                "python": "/home/valmir/workspace/venv_py27/bin/python",
                "payload": "observations/first_run/first_run_dec8_1k.config.yaml",
                "timeout_s": 120.0,
            }
        }
    )
    skarab = plan.settings().skarab
    assert skarab.script == "pipelines/python/uirapuru_decimation8_1k.py"
    assert skarab.python.endswith("venv_py27/bin/python")
    assert skarab.payload.endswith("first_run_dec8_1k.config.yaml")
    assert skarab.timeout_s == 120.0


def test_parse_skarab_defaults_are_empty_and_safe() -> None:
    """A plan that says nothing about the field reaches no board."""
    skarab = parse_observation_plan({}).settings().skarab
    assert (skarab.script, skarab.python, skarab.payload) == ("", "", "")
    assert skarab.timeout_s == 300.0


def test_the_request_carries_the_products_of_the_payload() -> None:
    """Four products per channel: the plan says which ones are recorded."""
    plan = parse_observation_plan(
        {
            "acquisition": {"payload_products": ["xx", "re_xy"]},
            "observations": [{"id": "01", "name": "sky"}],
        }
    )

    request = build_observation_requests(plan)[0]

    assert request.payload_products == ("xx", "re_xy")
    # and it reaches the acquisition spec, which builds the orchestrator argv
    spec = build_acquisition_spec(request, output_path="/tmp/o.hdf")
    assert spec.payload_products == ("xx", "re_xy")


def test_the_products_default_to_the_whole_correlation_set() -> None:
    """A plan that says nothing records all four products, not one of them."""
    plan = parse_observation_plan({"observations": [{"id": "01", "name": "sky"}]})

    request = build_observation_requests(plan)[0]

    assert request.payload_products == ("xx", "yy", "re_xy", "im_xy")


def test_the_request_carries_the_upload_decision() -> None:
    """``[acquisition] upload_fpg = false`` reaches the board config."""
    plan = parse_observation_plan(
        {
            "acquisition": {"upload_fpg": False},
            "observations": [{"id": "01", "name": "no_upload"}],
        }
    )

    request = build_observation_requests(plan)[0]

    assert request.upload_fpg is False
    assert request.skarab.upload is False
    assert request.skarab.profile == plan.acquisition.device_profile
