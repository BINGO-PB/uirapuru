"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/ports/__init__.py

Ports for the recording client (receiver + SDHDF sink).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_record.ports.receiver import StreamReceiverPort
from uirapuru_record.ports.sink import SdhdfSinkPort

__all__ = ["SdhdfSinkPort", "StreamReceiverPort"]
