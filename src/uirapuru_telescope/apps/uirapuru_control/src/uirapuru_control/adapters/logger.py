"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/logger.py

Logging for the control plane (Fase 7): follows the Uirapuru apps pattern
(``uirapuru_acquire/logger.py``) — stdout plus a rotating file under a
configurable ``log_dir`` — with typed annotations. Idempotent for a given
logger name so repeated wiring never duplicates handlers.

Messages are never built with f-strings inside the logging call (ruff ``G``
rule): the message is assigned to a variable first.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

_MAX_BYTES = 10 * 1024 * 1024
_BACKUP_COUNT = 5
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_FILE_NAME = "uirapuru_control.log"


def build_logger(
    name: str = "uirapuru_control",
    log_dir: str | Path = "/var/log/uirapuru",
    *,
    level: int = logging.INFO,
    log_to_stdout: bool = True,
    log_to_file: bool = True,
) -> logging.Logger:
    """Return a configured logger (idempotent for a given ``name``)."""
    logger = logging.getLogger(name)
    logger.setLevel(level)
    if logger.handlers:
        return logger
    formatter = logging.Formatter(_FORMAT)

    if log_to_stdout:
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        logger.addHandler(stream)

    if log_to_file:
        try:
            directory = Path(log_dir)
            directory.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                directory / _FILE_NAME,
                maxBytes=_MAX_BYTES,
                backupCount=_BACKUP_COUNT,
            )
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError:
            # the log directory may not be writable (e.g. /var/log/uirapuru);
            # stdout logging alone is enough then
            pass

    return logger
