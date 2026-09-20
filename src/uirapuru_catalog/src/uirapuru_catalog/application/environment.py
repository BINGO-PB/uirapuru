"""src/uirapuru_catalog/src/uirapuru_catalog/application/environment.py

Reading the software environment of the control host.

The environment is *evidence of a build*, not of an observation: which kernel,
which python, which numpy and which HDF5 the control side ran is what makes a
crash next year explainable. Two sources are accepted:

* a JSON document written by the control host (the same path the SDHDF metadata
  caches), read with :mod:`~uirapuru_catalog.application.json_read` so that a
  half-written file still records what it did manage to say;
* a probe of the running interpreter (:func:`local_environment`), for the
  operator importing on the control host itself.

The probe is a *convenience, not a source of truth*: it reports the process that
runs ``uirapuru-catalog``. Importing from another machine therefore records the
wrong host, which is why the CLI asks for the document when there is one.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import platform
import re
import socket
from dataclasses import dataclass
from pathlib import Path

from uirapuru_catalog.application.json_read import (
    as_list,
    as_mapping,
    as_text,
)
from uirapuru_catalog.domain.models import EnvironmentDraft

#: ``"GCC 13.2.0"`` -> ``13.2.0`` (the interpreter reports its own compiler).
_GCC = re.compile(r"GCC\s+([0-9][0-9.]*)")

#: Accepted spellings for the keys that name the acquisition software.
_SOFTWARE_KEYS = ("acquisition_software_name", "software_name", "script_name")
_SOFTWARE_HASH_KEYS = ("acquisition_software_hash", "software_sha256", "script_sha256")


class EnvironmentError(ValueError):
    """The environment document cannot be read, or is not what it claims to be."""


@dataclass(frozen=True)
class EnvironmentDoc:
    """An environment document, mapped to a catalog draft."""

    draft: EnvironmentDraft
    source: Path


def _sections(document: dict[str, object]) -> list[dict[str, object]]:
    """Return the blocks to search, most specific (top level) first."""
    return [
        document,
        as_mapping(document.get("environment")),
        as_mapping(document.get("software")),
    ]


def _first_text(document: dict[str, object], keys: tuple[str, ...]) -> str | None:
    """Read the first key that is present, at the top level or in a block."""
    for section in _sections(document):
        for key in keys:
            value = as_text(section, key)
            if value is not None:
                return value
    return None


def _first_list(document: dict[str, object], keys: tuple[str, ...]) -> list[object] | None:
    for section in _sections(document):
        for key in keys:
            value = as_list(section.get(key))
            if value is not None:
                return value
    return None


def _software(document: dict[str, object]) -> tuple[str | None, str | None]:
    """Read ``(name, sha256)`` of the acquisition software.

    The verbose spellings are accepted anywhere in the document; the short
    ``name``/``sha256`` only inside the ``software`` block, where they cannot
    mean anything else.
    """
    name = _first_text(document, _SOFTWARE_KEYS)
    digest = _first_text(document, _SOFTWARE_HASH_KEYS)
    block = as_mapping(document.get("software"))
    return (
        name if name is not None else as_text(block, "name"),
        digest if digest is not None else as_text(block, "sha256"),
    )


def load_environment(path: str | Path) -> EnvironmentDoc:
    """Read an environment document and map it to an :class:`EnvironmentDraft`."""
    source = Path(path)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except OSError as exc:
        message = f"{source}: cannot be read ({exc})"
        raise EnvironmentError(message) from exc
    except json.JSONDecodeError as exc:
        message = f"{source}: not valid JSON ({exc})"
        raise EnvironmentError(message) from exc
    if not isinstance(document, dict):
        message = f"{source}: expected an object at the top level"
        raise EnvironmentError(message)
    software_name, software_hash = _software(document)
    draft = EnvironmentDraft(
        host=_first_text(document, ("host",)),
        os=_first_text(document, ("os",)),
        kernel=_first_text(document, ("kernel",)),
        cpu=_first_text(document, ("cpu",)),
        python=_first_text(document, ("python",)),
        gcc=_first_text(document, ("gcc",)),
        hdf_version=_first_text(document, ("hdf_version",)),
        numpy_version=_first_text(document, ("numpy_version",)),
        astropy_version=_first_text(document, ("astropy_version",)),
        acquisition_software_name=software_name,
        acquisition_software_hash=software_hash,
        other_python=_first_list(document, ("other_python",)),
        other_c=_first_list(document, ("other_c",)),
    )
    return EnvironmentDoc(draft=draft, source=source)


def _os_name() -> str:
    """Prefer the distribution name (``/etc/os-release``) over the bare kernel."""
    try:
        release = Path("/etc/os-release").read_text(encoding="utf-8")
    except OSError:
        return platform.system()
    for line in release.splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == "PRETTY_NAME":
            return value.strip().strip('"')
    return platform.system()


def _gcc_version() -> str | None:
    """The GCC version reported by the interpreter that built python, if any."""
    match = _GCC.search(platform.python_compiler())
    return None if match is None else match.group(1)


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _hdf_version() -> str | None:
    """The HDF5 *library* version (what the files were written with).

    Imported by name through :mod:`importlib` because h5py is an optional
    dependency of the control side, not of the catalog.
    """
    if importlib.util.find_spec("h5py") is None:
        return None
    try:
        module = importlib.import_module("h5py.version")
    except ImportError:  # pragma: no cover - find_spec said it was there
        return None
    value = getattr(module, "hdf5_version", None)
    return None if value is None else str(value)


def local_environment() -> EnvironmentDraft:
    """Probe the host running this process for its software environment."""
    return EnvironmentDraft(
        host=socket.gethostname(),
        os=_os_name(),
        kernel=platform.release(),
        cpu=platform.machine(),
        python=platform.python_version(),
        gcc=_gcc_version(),
        hdf_version=_hdf_version(),
        numpy_version=_package_version("numpy"),
        astropy_version=_package_version("astropy"),
    )
