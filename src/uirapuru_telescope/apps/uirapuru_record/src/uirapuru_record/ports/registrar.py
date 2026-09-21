"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/ports/registrar.py

``RunRegistrarPort`` — what the SDHDF sink asks of the telescope catalog.

The sink is an adapter of the recorder and the catalog is a separate project
(ADR-0011 §11), so this port is the seam between them. It speaks the catalog's
own vocabulary (``RunInfo``, ``PassInfo``, ``ProductDraft``) on purpose: a
second set of data classes would only have to be translated back into these,
and the ``*Draft`` objects *are* the catalog's public contract.

The method names describe what the recorder does with the **file**, not what the
catalog does with its tables: one SDHDF file is one run, and the calibration
passes appended to that file are passes of the same run — never separate runs.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # pragma: no cover - typing only, keeps the import path light
    from uirapuru_catalog.domain.enums import (
        PassKind,
        RunStatus,
        SourceKind,
        StreamTransport,
    )
    from uirapuru_catalog.domain.models import PassInfo, ProductDraft, RunInfo


class RunRegistrarPort(Protocol):
    """Registration of a recording session in the telescope catalog."""

    def start_run(
        self,
        *,
        name: str,
        utc_start: datetime,
        observer: str | None = None,
        session_name: str | None = None,
        calibration_mode: str | None = None,
        force: bool = False,
    ) -> RunInfo:
        """Open the run ``name``, creating the inventory it needs.

        ``force`` allows updating a run that is already closed (the calibration
        append case); without it a closed run is refused.
        """
        ...

    def recorded_run(self, *, name: str) -> RunInfo | None:
        """The run already recorded under ``name``, or ``None``.

        The recorder asks this before it writes: the SDHDF path is deterministic
        (one file is one run), so a second session with the same name would
        overwrite the very file the catalog froze and hashed.
        """
        ...

    def start_pass(
        self,
        *,
        run_name: str,
        kind: PassKind,
        utc_start: datetime | None = None,
        n_channels: int | None = None,
        source: SourceKind | None = None,
        stream_transport: StreamTransport | None = None,
        description: str | None = None,
        force: bool = False,
    ) -> PassInfo:
        """Append a pass to ``run_name``; the ordinal is assigned by the registrar."""
        ...

    def finish_run(
        self,
        *,
        name: str,
        utc_end: datetime,
        products: Sequence[ProductDraft],
        status: RunStatus | None = None,
        calibration_mode: str | None = None,
        force: bool = False,
        leave_open: bool = False,
    ) -> RunInfo:
        """Close the run and register its products (merged, never dropped).

        ``status`` is how the recording ended. ``None`` means a completed
        session; ``ABORTED`` is what a session that landed no data gets, because
        the runbook's own success criterion is at least one integration — a run
        that claims ``completed`` with an empty file is a lie the catalog keeps.

        ``leave_open`` registers the products and the file hash but leaves the
        run **running**: this session was one part of an observation and another
        part is still to come (a calibration after manual work on the receiver).
        The open run is also what tells the next session that the file is
        resumed rather than overwritten.
        """
        ...
