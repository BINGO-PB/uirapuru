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
    from uirapuru_catalog.domain.enums import PassKind, SourceKind, StreamTransport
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
        calibration_mode: str | None = None,
        force: bool = False,
    ) -> RunInfo:
        """Close the run and register its products (merged, never dropped)."""
        ...
