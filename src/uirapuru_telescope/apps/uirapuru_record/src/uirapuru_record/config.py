"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/config.py

Configuration for the recording client: TOML via the standard library
(``tomllib``) plus a merge helper (defaults -> file -> CLI overrides).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import tomllib


def load_config(path: str | Path) -> dict[str, dict[str, Any]]:
    """Load a TOML config file into ``{section: {key: value}}``."""
    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    return {section: dict(values) for section, values in data.items()}


def merge_sections(
    defaults: dict[str, dict[str, Any]],
    *overrides: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Deep-merge section dicts; later overrides win per key."""
    merged: dict[str, dict[str, Any]] = {}
    for mapping in (defaults,) + overrides:
        for section, values in mapping.items():
            merged.setdefault(section, {}).update(values or {})
    return merged
