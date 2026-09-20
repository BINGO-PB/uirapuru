"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/__init__.py

Uirapuru control application (``uirapuru_control``).

Control-plane application that schedules SKARAB observations and manages the
lifecycle of the acquisition software and the SKARAB controller, receives
telemetry from the acquisition process and exposes a metrics/monitor HTTP
service — reusing the ``uirapuru_acquire`` / ``uirapuru_record`` /
``uirapuru_orchestrator`` applications behind ports (hexagonal). Planned in
``docs/plans/skarab_control.md``.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
