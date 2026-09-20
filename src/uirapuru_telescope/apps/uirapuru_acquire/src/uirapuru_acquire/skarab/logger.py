"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/logger.py

Logging to stdout and a rotating file under ``/var/log/uirapuru/``.

# BINGO Collaboration
# @BINGO-PB
"""

import logging
import logging.handlers
import os

DEFAULT_LOG_DIR = "/var/log/uirapuru"
_MAX_BYTES = 10 * 1024 * 1024
_BACKUP_COUNT = 5


def build_logger(
    name="uirapuru",
    log_dir=DEFAULT_LOG_DIR,
    level=logging.INFO,
    log_to_stdout=True,
    log_to_file=True,
):
    """Return a configured logger (idempotent for a given ``name``)."""
    logger = logging.getLogger(name)
    logger.setLevel(level)
    if logger.handlers:
        return logger
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    if log_to_stdout:
        stream = logging.StreamHandler()
        stream.setFormatter(fmt)
        logger.addHandler(stream)

    if log_to_file:
        try:
            if not os.path.isdir(log_dir):
                os.makedirs(log_dir)
            file_handler = logging.handlers.RotatingFileHandler(
                os.path.join(log_dir, "uirapuru.log"),
                maxBytes=_MAX_BYTES,
                backupCount=_BACKUP_COUNT,
            )
            file_handler.setFormatter(fmt)
            logger.addHandler(file_handler)
        except OSError:
            # /var/log/uirapuru may not be writable; stdout logging is enough.
            pass

    return logger
