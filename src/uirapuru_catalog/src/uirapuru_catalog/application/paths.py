"""src/uirapuru_catalog/src/uirapuru_catalog/application/paths.py

How the catalog writes a file path down, and how it reads one back.

An artefact inside the repository is recorded **relative to the repository
root**; anything else keeps the path it was given. The reason is the field: the
same commit is checked out at `/share/lbarosi/UIRAPURU` on one machine and at
`/share/uirapuru` on another, so a bitstream recorded as an absolute path of the
machine that registered it stops existing everywhere else -- which is exactly
what `uirapuru-catalog verify` reported as `missing` for the `first_run_dec8_1k`
mode on the acquisition machine, from a design registered on the workstation.

Recording the path relative to the root makes the row mean the same thing in
every checkout, and the file is found again as long as the tree is the one that
was registered (the hash, not the path, is what protects the claim).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

#: Path of the catalog package inside the repository: the marker that tells the
#: repository root apart from any other ancestor of this file.
_PACKAGE_MARKER = "src/uirapuru_catalog/src/uirapuru_catalog"


def repository_root(start: str | Path | None = None) -> Path:
    """Return the repository that holds the catalog.

    Walks up from ``start`` (this file by default) looking for the directory
    that contains the catalog package at its own path. Falls back to the current
    directory for a tree that does not look like the repository (an installed
    copy, an unpacked wheel).
    """
    here = Path(start).resolve() if start is not None else Path(__file__).resolve()
    for candidate in (here, *here.parents):
        if (candidate / _PACKAGE_MARKER).is_dir():
            return candidate
    return Path.cwd()


def store_path(path: str | Path, *, root: Path | None = None) -> str:
    """Return the path to record for the file ``path``.

    Relative to the repository root when the file lives inside it, unchanged
    otherwise -- an artefact that is not part of the repository has nowhere to be
    relative to.
    """
    candidate = Path(path)
    base = repository_root() if root is None else root
    try:
        relative = candidate.resolve().relative_to(Path(base).resolve())
    except ValueError:
        return str(candidate)
    return relative.as_posix()


def resolve_path(recorded: str, *, root: Path | None = None) -> Path:
    """Return the file a recorded path names.

    A relative path is resolved from the repository root (see :func:`store_path`),
    which is also what makes the *older* rows -- and the register documentation
    generated before this rule existed -- resolve inside the tree that holds
    them.
    """
    if not recorded:
        return Path("")
    path = Path(recorded)
    if path.is_absolute():
        return path
    base = repository_root() if root is None else root
    return Path(base) / path
