"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/__init__.py

SKARAB-side layer of the Uirapuru acquisition software: the piece that talks
to the board (or to the simulated board), configures the FPG and produces the
data stream. This is the **only** part that has to run from the conda Python
2.7 environment on the acquisition machine, so it is written in the Python
2.7 + 3.x common subset (no type annotations, f-strings or dataclasses).

The receiving/processing side lives outside this subpackage
(``uirapuru_acquire.receiver``, pure Python 3).

# BINGO Collaboration
# @BINGO-PB
"""
