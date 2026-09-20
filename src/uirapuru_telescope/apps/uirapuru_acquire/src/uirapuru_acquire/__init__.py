"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/__init__.py

Uirapuru acquisition software, split in two layers:

- :mod:`uirapuru_acquire.skarab` — SKARAB control, FPG configuration and data
  production. Written in the Python 2.7 + 3.x common subset (like ``sdhdf_27``)
  because it runs from a conda Python 2.7 environment on the acquisition
  machine.
- ``uirapuru_acquire.receiver`` — the receiving/processing side (real SPEAD
  reception, chunking, statistics) that feeds the downstream chain. Plain
  Python 3.

The wire format shared by both layers (``frame``) and the ports (``ports``)
live at the package top level and stay Python 2.7 compatible.

# BINGO Collaboration
# @BINGO-PB
"""

__version__ = "0.1.0"
