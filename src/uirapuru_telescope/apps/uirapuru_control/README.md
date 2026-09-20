# uirapuru-control

Control plane of the Uirapuru/BINGO telescope: scheduler, telemetry,
metrics/monitor, launcher (local/SSH) and `status` with safe recovery for
SKARAB observations.

Member of the `uirapuru_telescope` uv workspace. The code was migrated here
from the former `bingo-sdhdf` distribution (sprint S2, 2026-09) and then into
the `UIRAPURU` repository together with the other telescope applications
(2026-09); see `docs/plans/` for the design/plan documents.

## Commands

```bash
uirapuru_control --help
uirapuru_control run --plan <observation.toml> --simulate
uirapuru_control status --plan <observation.toml> [--abort]
```

`observation.toml` is the single source of truth: it carries the session, the
acquisition decisions, the observation series, the SDHDF metadata **and** the
settings of this application (`[control]`, `[scheduler]`, `[launcher]`,
`[metrics]`, `[telemetry]`). The hardware is not described here — it lives in
the device profile YAML on the acquisition machine, named by
`[acquisition] device_profile`.
