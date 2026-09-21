"""src/uirapuru_catalog/src/uirapuru_catalog/application/session_report.py

Reading ``data/sessao_<UTC>.json`` — what the control session actually did.

The document is a *verdict plus evidence*: a top-level ``status``
(``ok``/``atencao``), the acquisition block (exit code, error, ADC state, the
SPEAD destination, the ``acc_cnt`` pair that shows the stream moved), the monitor
block (packets, rate) and the paths of the raw logs.

The catalog normalises the facts worth querying and keeps the whole document in
``raw``: normalising is what turns "every session whose ADC was not configured"
into a question, and keeping the raw copy is what keeps the normalisation
revisable.

The parser is deliberately tolerant, because a session that *failed* is the
interesting one and still has to be recordable: a missing or null block yields
empty fields instead of an exception. Only a file that cannot be read, or a
document that is not an object, is an error.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.json_read import (
    as_boolean,
    as_float,
    as_integer,
    as_list,
    as_mapping,
    as_text,
)
from uirapuru_catalog.application.paths import store_path
from uirapuru_catalog.domain.models import SessionReportDraft

#: ``"56.7 MB/s"`` -> ``56.7`` (the amount travels with its unit in the report).
_AMOUNT = re.compile(r"([0-9]*\.?[0-9]+)")


class SessionReportError(ValueError):
    """The session report cannot be read, or is not what it claims to be."""


@dataclass(frozen=True)
class SessionReportDoc:
    """A session report file, mapped to a catalog draft."""

    draft: SessionReportDraft
    source: Path


def _rate_mb_s(value: object) -> float | None:
    """Parse the monitor rate (``"56.7 MB/s"``) into megabytes per second."""
    if value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    match = _AMOUNT.search(str(value))
    return None if match is None else float(match.group(1))


def load_session_report(path: str | Path) -> SessionReportDoc:
    """Read ``data/sessao_<UTC>.json`` and map it to a :class:`SessionReportDraft`."""
    source = Path(path)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except OSError as exc:
        message = f"{source}: cannot be read ({exc})"
        raise SessionReportError(message) from exc
    except json.JSONDecodeError as exc:
        message = f"{source}: not valid JSON ({exc})"
        raise SessionReportError(message) from exc
    if not isinstance(document, dict):
        message = f"{source}: expected an object at the top level"
        raise SessionReportError(message)

    acquisition = as_mapping(document.get("acquisition"))
    monitor = as_mapping(document.get("monitor"))
    stream = as_mapping(acquisition.get("stream"))
    destinations = as_mapping(acquisition.get("spead_destinations"))
    draft = SessionReportDraft(
        path=store_path(source),
        sha256=sha256_file(source),
        status=as_text(document, "status"),
        exit_code=as_integer(acquisition, "exit_code"),
        error=as_text(acquisition, "error"),
        adc_configured=as_boolean(acquisition, "adc_configured"),
        ddc_centre_freq_hz=as_float(acquisition, "adc_ddc_centre_freq_hz"),
        spead_dest_ip=as_text(destinations, "dest_ip"),
        spead_dest_port=as_integer(destinations, "dest_port"),
        acc_cnt_first=as_integer(stream, "first"),
        acc_cnt_second=as_integer(stream, "second"),
        packets=as_integer(monitor, "packets"),
        rate_mb_s=_rate_mb_s(monitor.get("rate")),
        warnings=as_list(acquisition.get("warnings")),
        raw=document,
    )
    return SessionReportDoc(draft=draft, source=source)
