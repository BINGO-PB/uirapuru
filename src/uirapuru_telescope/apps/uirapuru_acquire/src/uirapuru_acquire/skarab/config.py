"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/config.py

Configuration for the acquisition controller: a small TOML-subset parser
(Python 2.7 compatible) plus a merge helper (defaults -> file -> overrides).

Only the TOML subset needed by ``uirapuru_acquire.py`` is supported:
``[section]`` headers, ``key = value`` (strings, numbers, booleans, arrays),
``#`` comments.

# BINGO Collaboration
# @BINGO-PB
"""

_TRUE = "true"
_FALSE = "false"


def _parse_value(value):
    """Parse a single TOML-ish value into a Python object."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_value(part.strip()) for part in inner.split(",")]
    if value.startswith("{") and value.endswith("}"):
        inner = value[1:-1].strip()
        result = {}
        for part in inner.split(","):
            key, _, val = part.partition("=")
            result[key.strip()] = _parse_value(val.strip())
        return result
    if value == _TRUE:
        return True
    if value == _FALSE:
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def parse_toml(text):
    """Parse a TOML-subset string into ``{section: {key: value}}``."""
    result = {}
    section = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            result.setdefault(section, {})
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        result.setdefault(section, {})[key.strip()] = _parse_value(value)
    return result


def load_config(path):
    """Load a TOML config file into ``{section: {key: value}}``."""
    with open(path, "r") as handle:
        return parse_toml(handle.read())


def merge_sections(defaults, *overrides):
    """Deep-merge section dicts; later overrides win per key."""
    merged = {}
    for mapping in (defaults,) + overrides:
        for section, values in mapping.items():
            target = merged.setdefault(section, {})
            target.update(values or {})
    return merged
