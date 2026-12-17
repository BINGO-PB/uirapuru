Third-party and derived material
--------------------------------

The MIT license above covers the software of the Uirapuru/BINGO collaboration
written for this repository. It does not relicense third-party work that this
repository uses, adapts or ships:

- `pipelines/python/uirapuru_decimation8_1k.py` is adapted from PERALEX
  ELECTRONICS (PTY) LTD code (copyright (c) 2021, released to clients where
  contracted), adapted by Mathews Chirindo (SARAO). Its own header carries the
  provenance and must be preserved.
- `repositories/` holds external clones fetched by `make repositories`
  (`casperfpga`, `mlib_devel`, `skarab_yb_docs`). They are separate works with
  their own licenses — `casperfpga` is GPL-2.0, see
  `repositories/casperfpga/LICENSE.txt` — and are not covered by this license.
- `assets/docs/` keeps vendor documentation and manuals reproduced for field
  reference; the rights remain with their authors.
