"""src/uirapuru_catalog/src/uirapuru_catalog/application/firmware_doc.py

Reading the artefacts of a design: the register documentation generated from a
bitstream, the runtime configuration of a mode, and the control script.

This module is a **pure function of the files** on purpose — no database, no
git, no network — so importing an artefact is testable against the real files of
the repository and the CLI stays a thin wrapper over it.

What it refuses to do matters as much as what it does: the bitstream hash the
documentation declares is **recomputed** whenever the ``.fpg`` is reachable. A
document that survives an edit of the artefact it describes is exactly the stale
evidence this catalog exists to prevent, so a mismatch is an error, not a
warning.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml

from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.paths import resolve_path, store_path
from uirapuru_catalog.domain.models import (
    ConfigProfileDraft,
    ControlSoftwareDraft,
    FirmwareImageDraft,
    RegisterMapDraft,
)

#: ``#!/usr/bin/env python2.7`` -> ``2.7`` (the interpreter the script needs).
_SHEBANG = re.compile(r"^#!.*?python(\d+(?:\.\d+)?)", re.MULTILINE)

#: ``parser.add_argument("--stop", ...)`` -> ``--stop`` (what the script accepts).
_ARGV_OPTION = re.compile(r"""add_argument\(\s*['"](--[a-z0-9-]+)['"]""")

#: Suffixes stripped from a file name to obtain the artefact name.
_CONFIG_SUFFIXES = (".config.yaml", ".yaml", ".yml")


class FirmwareDocError(ValueError):
    """The documentation is unusable, or it does not describe its artefact."""


@dataclass(frozen=True)
class FirmwareDoc:
    """A generated register documentation, mapped to the drafts of a mode."""

    firmware: FirmwareImageDraft
    register_map: RegisterMapDraft
    source: Path
    #: Whether the bitstream hash was recomputed from the ``.fpg`` (it is only
    #: possible when the file is reachable from this machine).
    bitstream_checked: bool = False


def _load_yaml(path: Path) -> dict[str, object]:
    """Load a YAML mapping, reporting the file rather than the parser."""
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        message = f"{path}: cannot be read ({exc})"
        raise FirmwareDocError(message) from exc
    except yaml.YAMLError as exc:
        message = f"{path}: not valid YAML ({exc})"
        raise FirmwareDocError(message) from exc
    if not isinstance(loaded, dict):
        message = f"{path}: expected a mapping at the top level"
        raise FirmwareDocError(message)
    return loaded


def _section(document: dict[str, object], key: str) -> dict[str, object]:
    value = document.get(key)
    if not isinstance(value, dict):
        message = f"missing or malformed {key!r} section"
        raise FirmwareDocError(message)
    return value


def _text(document: dict[str, object], key: str) -> str | None:
    value = document.get(key)
    return None if value is None else str(value)


def _integer(document: dict[str, object], key: str) -> int | None:
    value = document.get(key)
    return None if value is None else int(str(value))


def _mapping_or_none(value: object) -> dict[str, object] | None:
    return dict(value) if isinstance(value, dict) else None


def _timestamp(text: str | None) -> datetime | None:
    """Parse the generator's ``2026-09-18 15:18:20`` (or an ISO-8601) as UTC."""
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace(" ", "T", 1))
    except ValueError as exc:
        message = f"cannot parse {text!r} as a time"
        raise FirmwareDocError(message) from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def load_firmware_doc(path: str | Path, *, verify_bitstream: bool = True) -> FirmwareDoc:
    """Read a generated register documentation and map it to catalog drafts.

    ``verify_bitstream`` recomputes the ``.fpg`` hash when the file exists, and
    raises :class:`FirmwareDocError` when it no longer matches the document. When
    the bitstream is not reachable (another machine, an offline archive) the
    documented hash is used as it is, and ``bitstream_checked`` says so.
    """
    source = Path(path)
    document = _load_yaml(source)
    firmware = _section(document, "firmware")
    described = _section(firmware, "file")
    digest = _text(described, "sha256")
    if not digest:
        message = f"{source}: the documentation carries no bitstream hash"
        raise FirmwareDocError(message)

    bitstream = _text(described, "path") or ""
    checked = False
    if verify_bitstream and bitstream and resolve_path(bitstream).is_file():
        actual = sha256_file(resolve_path(bitstream))
        if actual != digest:
            message = (
                f"{source}: the bitstream changed since the documentation was generated "
                f"(documented {digest[:12]}, found {actual[:12]}) — regenerate it"
            )
            raise FirmwareDocError(message)
        checked = True

    design = _mapping_or_none(firmware.get("design")) or {}
    generated_at = _timestamp(_text(firmware, "generated_at"))
    registers = _mapping_or_none(document.get("registers"))
    register_count = _integer(firmware, "register_count")
    if register_count is None and registers is not None:
        register_count = len(registers)

    firmware_draft = FirmwareImageDraft(
        name=_text(firmware, "name") or source.stem,
        path=bitstream,
        sha256=digest,
        md5=_text(described, "md5"),
        size_bytes=_integer(described, "size_bytes"),
        interface_version=_integer(firmware, "interface_version"),
        hw_sys=None if design.get("hw_sys") is None else str(design["hw_sys"]),
        yellow_blocks=_mapping_or_none(firmware.get("yellow_blocks")),
        checksums=_mapping_or_none(firmware.get("checksums")),
        design=design or None,
        git=_mapping_or_none(firmware.get("git")),
        register_doc_generated_at=generated_at,
    )
    register_map_draft = RegisterMapDraft(
        firmware_sha256=digest,
        path=store_path(source),
        sha256=sha256_file(source),
        generator=_text(firmware, "generator"),
        generated_at=generated_at,
        register_count=register_count,
        registers=registers,
        constants=_mapping_or_none(document.get("constants")),
        symbolic_values=_mapping_or_none(document.get("symbolic_values")),
        python_script=_mapping_or_none(document.get("python_script")),
    )
    return FirmwareDoc(
        firmware=firmware_draft,
        register_map=register_map_draft,
        source=source,
        bitstream_checked=checked,
    )


def load_config_profile(path: str | Path) -> ConfigProfileDraft:
    """Read a ``<design>.config.yaml`` and map it to a profile draft."""
    source = Path(path)
    values = _load_yaml(source)
    name = source.name
    for suffix in _CONFIG_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return ConfigProfileDraft(
        name=name,
        path=store_path(source),
        sha256=sha256_file(source),
        values=values,
    )


def describe_control_software(
    path: str | Path, *, version: str | None = None
) -> ControlSoftwareDraft:
    """Describe a control script: its hash, its interpreter and its options.

    Everything recorded here is *extracted from the file* — the interpreter from
    the shebang, the options from its ``add_argument`` calls — so the row cannot
    claim something the script does not say.
    """
    source = Path(path)
    text = source.read_text(encoding="utf-8", errors="replace")
    shebang = _SHEBANG.search(text)
    options = sorted(set(_ARGV_OPTION.findall(text)))
    return ControlSoftwareDraft(
        name=source.stem,
        path=store_path(source),
        sha256=sha256_file(source),
        version=version,
        python_version=None if shebang is None else shebang.group(1),
        contract={"argv_options": options},
    )
