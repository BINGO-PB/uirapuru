"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/ansi.py

ANSI color helpers used to report SKARAB status and properties read from the
board. Falls back to plain text when colors are disabled.

# BINGO Collaboration
# @BINGO-PB
"""

_CODES = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "magenta": "\033[35m",
    "cyan": "\033[36m",
}


def colorize(text, color="green", enabled=True):
    """Wrap ``text`` in the ANSI code for ``color`` (plain when disabled)."""
    if not enabled:
        return text
    code = _CODES.get(color, _CODES["green"])
    return "%s%s%s" % (code, text, _CODES["reset"])


def banner(text, enabled=True):
    """A section banner line."""
    return colorize("== %s ==" % text, "cyan", enabled)


def ok(text, enabled=True):
    return colorize(text, "green", enabled)


def warn(text, enabled=True):
    return colorize(text, "yellow", enabled)


def error(text, enabled=True):
    return colorize(text, "red", enabled)


def key_value(key, value, enabled=True):
    """``key: value`` with the key highlighted."""
    return "%s%s%s: %s" % (
        _CODES["bold"] if enabled else "",
        key,
        _CODES["reset"] if enabled else "",
        value,
    )
