"""src/uirapuru_catalog/src/uirapuru_catalog/application/hashing.py

Content hashing: the anchor of every traceability claim in the catalog.

A product is identified by *content*, not by path: files move, get re-exported
or are copied between machines, and a path is not evidence. ``sha256`` is the
canonical digest (the ecosystem already uses it for ``BITSTREAM_HASH`` /
``DIAGRAM_HASH`` in the SDHDF file and for the register-map YAML), and it is
computed streaming so that a multi-GB waterfall never lands in memory.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import hashlib
from pathlib import Path

#: Read size while hashing: 4 MiB keeps the syscall overhead irrelevant.
CHUNK_SIZE = 1 << 22


def sha256_file(path: str | Path) -> str:
    """Return the lowercase hex SHA-256 digest of the file at ``path``."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    """Return the SHA-256 digest of ``text`` (UTF-8), used for plan snapshots."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
