"""src/uirapuru_catalog/src/uirapuru_catalog/application/json_read.py

Tolerant readers for the JSON documents the telescope side leaves behind.

The acquisition writes ``data/sessao_<UTC>.json`` and the control host writes an
environment document; both are *evidence*, written by a process that may have
failed halfway. A reader here therefore never raises on a missing key, a null
value or a number that travelled as a string: it returns ``None`` (or an empty
mapping) and lets the caller decide what an empty field means. The one thing
that is always an error is a document that cannot be read at all.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Mapping


def as_mapping(value: object) -> dict[str, object]:
    """Return ``value`` as a mapping, or an empty one (blocks may be absent)."""
    return dict(value) if isinstance(value, Mapping) else {}


def as_text(container: Mapping[str, object], key: str) -> str | None:
    """Read ``container[key]`` as text, unless it is absent or null."""
    value = container.get(key)
    return None if value is None else str(value)


def as_float(container: Mapping[str, object], key: str) -> float | None:
    """Read ``container[key]`` as a float, tolerating a numeric string."""
    value = container.get(key)
    if value is None:
        return None
    try:
        return float(str(value))
    except ValueError:
        return None


def as_integer(container: Mapping[str, object], key: str) -> int | None:
    """Read ``container[key]`` as an integer (``"8512"`` is an integer)."""
    number = as_float(container, key)
    return None if number is None else int(number)


def as_boolean(container: Mapping[str, object], key: str) -> bool | None:
    """Read ``container[key]`` as a boolean, with an explicit vocabulary."""
    value = container.get(key)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    return None


def as_list(value: object) -> list[object] | None:
    """Return ``value`` as a list, unless it is absent or not a list."""
    return None if value is None else list(value) if isinstance(value, list) else None
