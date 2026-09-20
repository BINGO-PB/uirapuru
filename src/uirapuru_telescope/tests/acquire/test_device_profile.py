"""src/uirapuru_telescope/tests/acquire/test_device_profile.py

Device profiles: the hardware truth (board IPs, FPG path, register values and
the SPEAD destination slots) read from the YAML that ``observation.toml`` names
through ``[acquisition] device_profile``.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

import pytest

from uirapuru_acquire.skarab.adapters.device_profile import (
    DeviceProfileError,
    coerce_register_value,
    load_profile,
    profile_path,
    profile_registers,
    spead_destination,
)

pytest.importorskip("yaml")

#: shape of the field profile
#: (``Observations/Uirapuru_24h_31082026/uirapuru_decimation8_1k.config.yaml``)
_PROFILE = """
skarab:
  ips:
    - 10.0.7.2
  timeout: 1.0
fpg:
  file: ../fpg/uirapuru_decimation8_1k_fix.fpg
  upload: true
adc:
  decimation_rate: 8
spead:
  enabled: true
  registers:
    dest_ip: null
    dest_port: null
registers:
  acc_len: 366210
  fft_shift: 1023
  shift: 0
capture:
  blocks:
    - mem_left_0_0
    - mem_left_0_1
"""


@pytest.fixture
def profile_file(tmp_path: Path) -> Path:
    path = tmp_path / "uirapuru_decimation8_1k.config.yaml"
    path.write_text(_PROFILE)
    return path


def test_coerce_register_value_handles_numbers_and_addresses() -> None:
    assert coerce_register_value(366210) == 366210
    assert coerce_register_value(True) == 1
    assert coerce_register_value(False) == 0
    assert coerce_register_value(12.9) == 12
    assert coerce_register_value("0x20") == 32
    assert coerce_register_value("8512") == 8512
    # an IPv4 address becomes the 32-bit integer the firmware expects
    assert coerce_register_value("10.0.7.20") == 0x0A000714
    assert coerce_register_value("127.0.0.1") == 0x7F000001


def test_coerce_register_value_rejects_an_invalid_address() -> None:
    with pytest.raises(ValueError):
        coerce_register_value("10.0.7.999")


def test_profile_path_expands_a_name_and_keeps_a_file() -> None:
    expanded = profile_path("uirapuru_decimation8_1k", "/opt/yaml")

    assert expanded == "/opt/yaml/uirapuru_decimation8_1k.config.yaml"
    assert profile_path("custom.yaml", "/opt/yaml") == "custom.yaml"


def test_load_profile_reads_the_sections_this_side_needs(profile_file: Path) -> None:
    profile = load_profile(str(profile_file))

    assert profile["ips"] == ["10.0.7.2"]
    assert profile["fpg_file"] == "../fpg/uirapuru_decimation8_1k_fix.fpg"
    assert profile["upload"] is True
    assert profile["registers"] == {"acc_len": 366210, "fft_shift": 1023, "shift": 0}
    assert profile["spead_enabled"] is True
    # the destination ships as null slots, for the run to fill
    assert profile["spead_registers"] == {"dest_ip": None, "dest_port": None}


def test_load_profile_rejects_a_missing_or_broken_file(tmp_path: Path) -> None:
    with pytest.raises(DeviceProfileError):
        load_profile(str(tmp_path / "nope.config.yaml"))

    broken = tmp_path / "broken.config.yaml"
    broken.write_text("skarab: [1, 2\n")
    with pytest.raises(DeviceProfileError):
        load_profile(str(broken))

    listing = tmp_path / "list.config.yaml"
    listing.write_text("- 1\n- 2\n")
    with pytest.raises(DeviceProfileError):
        load_profile(str(listing))


def test_spead_destination_lets_the_run_fill_the_null_slots(profile_file: Path) -> None:
    profile = load_profile(str(profile_file))

    # nothing from the run: the null slots stay unwritten
    assert spead_destination(profile) == {}
    assert spead_destination(profile, "10.0.7.20", 8512) == {
        "dest_ip": "10.0.7.20",
        "dest_port": 8512,
    }


def test_profile_registers_merges_the_design_values_with_the_destination(
    profile_file: Path,
) -> None:
    profile = load_profile(str(profile_file))

    registers = profile_registers(profile, "10.0.7.20", 8512)

    assert registers["acc_len"] == 366210
    assert registers["fft_shift"] == 1023
    assert registers["dest_ip"] == 0x0A000714
    assert registers["dest_port"] == 8512
