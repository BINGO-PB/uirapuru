"""src/uirapuru_telescope/tests/acquire/test_config.py

TOML-subset parser and section merge used by the acquisition controller.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_acquire.skarab.config import merge_sections, parse_toml


def test_parse_sections_scalars_and_arrays() -> None:
    text = """
    # comment
    [acquire]
    skarab_host = "10.0.0.3"
    duration = 12.5
    nchannels = 1024
    daemon = true
    color = false

    [skarab]
    init = { acc_len = 366210 }
    """
    data = parse_toml(text)
    assert data["acquire"]["skarab_host"] == "10.0.0.3"
    assert data["acquire"]["duration"] == 12.5
    assert data["acquire"]["nchannels"] == 1024
    assert data["acquire"]["daemon"] is True
    assert data["acquire"]["color"] is False
    assert data["skarab"]["init"]["acc_len"] == 366210


def test_parse_arrays() -> None:
    data = parse_toml("channels = [0, 1, 2]\nnames = ['a', 'b']\n")
    assert data[""]["channels"] == [0, 1, 2]
    assert data[""]["names"] == ["a", "b"]


def test_merge_sections_later_wins() -> None:
    defaults = {"acquire": {"duration": 0.0, "nchannels": 1024}}
    overrides = {"acquire": {"duration": 5.0}}
    merged = merge_sections(defaults, overrides)["acquire"]
    assert merged["duration"] == 5.0
    assert merged["nchannels"] == 1024
