"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/application/launch.py

Builds the acquisition payload (Fase 5/6): maps an :class:`AcquisitionSpec`
onto the configuration sections/command line understood by the Uirapuru apps
(``uirapuru_acquire`` / ``uirapuru_record`` / ``uirapuru_orchestrator``),
renders a TOML payload and renders the record/orchestrator CLI arguments.
The launchers (local/SSH) consume this module, keeping the exact flags in one
place.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import getpass
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from uirapuru_control.domain.models import AcquisitionSpec, ObservationRequest

# The Uirapuru apps run as installed modules (uv workspace members) — spawning
# by ``python -m <module>`` decouples the launcher from any filesystem layout.
RECORD_MODULE = "uirapuru_record.uirapuru_record"
ORCHESTRATOR_MODULE = "uirapuru_orchestrator.uirapuru_orchestrator"

#: observation modes that record into ``calibrator_data`` instead of
#: ``astronomy_data``
_CALIBRATION_LOADS = ("hot", "warm", "cold")


def payload_sections(spec: AcquisitionSpec) -> dict[str, dict[str, object]]:
    """Map an AcquisitionSpec onto the Uirapuru app config sections.

    Sections mirror the ones the apps parse (``uirapuru_acquire`` /
    ``uirapuru_record`` TOML loaders) so a rendered payload round-trips with
    their ``load_config`` parsers.
    """
    return {
        "acquire": {
            "mode": spec.mode,
            "transport": spec.transport,
            "nchannels": spec.nchannels,
        },
        "record": {
            "transport": spec.transport,
            "unix_socket": spec.unix_socket,
            "nchannels": spec.nchannels,
            "duration": spec.duration_s,
            "flush_interval": spec.flush_interval,
            "flush_seconds": spec.flush_seconds,
            "compression": spec.compression,
        },
    }


def _format_value(value: object) -> str:
    """Format a scalar/list for the TOML subset used by the Uirapuru apps."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list | tuple):
        items = ", ".join(_format_value(item) for item in value)
        return f"[{items}]"
    raise TypeError(f"unsupported TOML value: {value!r}")


def render_payload_toml(payload: Mapping[str, Mapping[str, object]]) -> str:
    """Render a payload into the TOML subset parsed by the Uirapuru apps."""
    lines: list[str] = []
    for section, values in payload.items():
        lines.append(f"[{section}]")
        for key, value in values.items():
            if value is None:
                continue
            lines.append(f"{key} = {_format_value(value)}")
        lines.append("")
    return "\n".join(lines)


def build_record_args(
    spec: AcquisitionSpec,
    *,
    python: str,
    metadata_path: Path,
    db_url: str | None = None,
) -> list[str]:
    """Build the ``uirapuru_record`` CLI arguments for ``spec``."""
    args = [
        python,
        "-m",
        RECORD_MODULE,
        "--output",
        spec.output_path,
        "--metadata",
        str(metadata_path),
    ]
    if spec.transport == "unix":
        args += ["--transport", "unix", "--unix-socket", spec.unix_socket]
    if spec.duration_s and spec.duration_s > 0:
        args += ["--duration", str(spec.duration_s)]
    args += ["--nchannels", str(spec.nchannels)]
    if spec.flush_interval is not None:
        args += ["--flush-interval", str(spec.flush_interval)]
    if spec.flush_seconds is not None:
        args += ["--flush-seconds", str(spec.flush_seconds)]
    if spec.compression:
        args += ["--compression", spec.compression]
    # the catalog names the board after its ``backend`` inventory row: without
    # it the run is still recorded, but nothing answers "which board"
    if spec.backend:
        args += ["--backend", spec.backend]
    if db_url:
        args += ["--db-url", db_url]
    return args


def build_orchestrator_args(
    spec: AcquisitionSpec,
    *,
    python: str,
    metadata_path: Path,
    db_url: str | None = None,
    simulate: bool = True,
    acquire_python: str | None = None,
    record_python: str | None = None,
    bind_port: int | None = None,
) -> list[str]:
    """Build the ``uirapuru_orchestrator`` CLI arguments for ``spec``.

    The orchestrator is the acquisition-software process that coordinates the
    Uirapuru controller (``uirapuru_acquire``) and data server
    (``uirapuru_record``); ``--simulate`` runs it loopback without hardware
    (Fase 6 E2E). ``acquire_python``/``record_python`` default inside the
    orchestrator to its own interpreter.
    """
    args = [
        python,
        "-m",
        ORCHESTRATOR_MODULE,
        "--output",
        spec.output_path,
        "--metadata",
        str(metadata_path),
    ]
    if simulate:
        args.append("--simulate")
    if spec.mode:
        args += ["--mode", spec.mode]
    if spec.transport == "unix":
        args += ["--transport", "unix", "--unix-socket", spec.unix_socket]
    if spec.duration_s and spec.duration_s > 0:
        args += ["--duration", str(spec.duration_s)]
    args += ["--nchannels", str(spec.nchannels)]
    args += ["--spead-port", str(spec.spead_port)]
    args += ["--calibration-mode", spec.calibration_mode]
    # the hardware truth travels as a *name*: the machine that owns the profile
    # YAML reads it, and the SPEAD destination from the plan fills its slots
    if spec.device_profile:
        args += ["--device-profile", spec.device_profile]
    if spec.device_profile_dir:
        args += ["--device-profile-dir", spec.device_profile_dir]
    if spec.backend:
        args += ["--backend", spec.backend]
    args += ["--spead-dest-host", spec.spead_host]
    args += ["--spead-dest-port", str(spec.spead_port)]
    if not spec.upload_fpg:
        args.append("--no-upload")
    # which products of the payload become the recorded spectrum is a fact of
    # the design (the board carries four products per channel), so the plan
    # decides it -- and the recording client repeats it, because the product
    # axis of the SDHDF ``data`` array has to say which product each row is
    args += ["--payload-products", ",".join(spec.payload_products)]
    if spec.flush_interval is not None:
        args += ["--flush-interval", str(spec.flush_interval)]
    if spec.flush_seconds is not None:
        args += ["--flush-seconds", str(spec.flush_seconds)]
    # how long the orchestrator may spend closing the file has to reach it: only
    # the plan knows how big the file will be, and a grace that is too small
    # kills the close (empty UTC_END, run out of the catalog)
    if spec.stop_grace_s is not None:
        args += ["--stop-grace", str(spec.stop_grace_s)]
    if spec.compression:
        args += ["--compression", spec.compression]
    if db_url:
        args += ["--db-url", db_url]
    if bind_port is not None:
        args += ["--bind-port", str(bind_port)]
    if acquire_python:
        args += ["--acquire-python", acquire_python]
    if record_python:
        args += ["--record-python", record_python]
    return args


def _with_calibration(metadata: Mapping[str, Any], calibration_mode: str) -> dict[str, Any]:
    """Return a copy of ``metadata`` with ``observation.CALIBRATION_MODE`` set."""
    result: dict[str, Any] = {
        key: dict(value) if isinstance(value, dict) else value for key, value in metadata.items()
    }
    observation = result.get("observation")
    if not isinstance(observation, dict):
        observation = {}
        result["observation"] = observation
    observation["CALIBRATION_MODE"] = "ON" if calibration_mode in _CALIBRATION_LOADS else "OFF"
    return result


def build_observation_metadata(request: ObservationRequest) -> dict[str, object]:
    """Derive a minimal SDHDF observation-metadata template from a request.

    When ``request.metadata`` already carries SDHDF-shaped groups
    (``project``/``observation``/...), it is passed through unchanged.
    Otherwise a minimal template is synthesized from the request: the device
    context (bitstream/connection) in ``metadata``, the observation name and
    the channel count. The engine fills the remaining fields from the schema
    defaults at ``init_observation`` time, so only these keys are needed.
    """
    source = dict(request.metadata or {})
    if "project" in source or "observation" in source:
        return _with_calibration(source, request.calibration_mode)
    device = source.get("device")
    device_info = device if isinstance(device, dict) else {}
    operator = getpass.getuser()
    return _with_calibration(
        {
            "project": {"REAL_USER": operator, "PROJECT_NAME": "Uirapuru First Light"},
            "observation": {
                "OBSERVER": operator,
                "OBSERVATION_TYPE": "SCAN",
                "UTC_START": "None",
            },
            "instrument": {
                "NAME": "backend-01",
                "MODEL": "Skarab",
                "BITSTREAM_NAME": request.skarab.fpg or str(device_info.get("bitstream", "")),
                "CONNECTION_TYPE": str(device_info.get("data_port", "40GbE")),
            },
            "receiver": {"RECEIVER_NAME": "UIRAPURU_REC_01", "DIAGRAM_FILE": "None"},
            "telescope": {"TELESCOPE_TYPE": "transit"},
            "beam": {"LABEL": "beam_0", "ALT": 0.0, "AZ": 0.0},
            "band": {"LABEL": "band_0", "NUMBER_OF_CHANNELS": request.nchannels},
        },
        request.calibration_mode,
    )


def write_metadata(spec: AcquisitionSpec, output_path: Path) -> Path:
    """Write ``spec.metadata`` next to the output SDHDF file.

    Returns the metadata JSON path consumed by ``uirapuru_record --metadata``.
    """
    metadata = output_path.with_suffix(".metadata.json")
    metadata.write_text(json.dumps(spec.metadata or {}, indent=2))
    return metadata
