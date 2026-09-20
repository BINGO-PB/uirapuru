"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/__init__.py

Recording client for the Uirapuru acquisition system: receives the UDP data
stream produced by ``uirapuru_acquire`` and saves it to an SDHDF file on disk
(integrating with ``bingo_sdhdf`` for the file format and ``uirapuru_catalog``
for the traceability of what was recorded — ADR-0011). Runs under Python
>= 3.12.

# BINGO Collaboration
# @BINGO-PB
"""

__version__ = "0.1.0"
