"""src/uirapuru_telescope/tests/orchestrator/test_orchestrator_commands.py

The orchestrator's command line: which flag each child receives.

The plan travels through two hops of argument forwarding
(``uirapuru_control`` -> ``uirapuru_orchestrator`` -> ``uirapuru_record``)
and a flag dropped in the middle is silent: the recording still happens, only
the catalog row loses the link to the board and to the mode that produced it.
These tests pin the flags that have to survive both hops.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import pytest

from uirapuru_orchestrator import uirapuru_orchestrator as cli


class _Captured:
    """What the CLI handed to :class:`Orchestrator`."""

    def __init__(self) -> None:
        self.record: list[str] = []
        self.acquire: list[str] | None = None
        self.control: list[str] = []
        self.kwargs: dict[str, object] = {}


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> _Captured:
    """Capture the child commands instead of starting them."""
    result = _Captured()

    class _Fake:
        def __init__(self, record_cmd, acquire_cmd=None, control_cmd=None, **kwargs):
            result.record = list(record_cmd)
            result.acquire = None if acquire_cmd is None else list(acquire_cmd)
            result.control = list(control_cmd or [])
            result.kwargs = dict(kwargs)

        def run(self, **kwargs):
            return 0

    monkeypatch.setattr(cli, "Orchestrator", _Fake)
    # main() installs its own SIGTERM/SIGINT handlers: a test must not hijack
    # the handlers of the process running it
    monkeypatch.setattr(cli.signal, "signal", lambda *args, **kwargs: None)
    return result


def _argv(*extra: str) -> list[str]:
    """The minimum command line, plus ``extra`` arguments."""
    return ["--output", "/tmp/o.hdf", "--metadata", "/tmp/o.metadata.json", *extra]


def _value(argv: list[str], flag: str) -> str | None:
    """The value of ``flag`` in ``argv``, or ``None`` when it is absent."""
    return argv[argv.index(flag) + 1] if flag in argv else None


def test_device_profile_names_the_mode_and_the_backend_is_forwarded(
    captured: _Captured,
) -> None:
    """``[acquisition] device_profile``/``device`` reach the recorder as
    ``--mode``/``--backend`` (the catalog resolves both by name)."""
    code = cli.main(
        _argv(
            "--device-profile",
            "first_run_dec8_1k",
            "--backend",
            "skarab_01",
            "--duration",
            "1",
        )
    )

    assert code == 0
    assert _value(captured.record, "--mode") == "first_run_dec8_1k"
    assert _value(captured.record, "--backend") == "skarab_01"


def test_the_catalog_url_reaches_the_recorder(captured: _Captured) -> None:
    cli.main(_argv("--db-url", "postgresql+psycopg://radio:radio@127.0.0.1:5432/uirapuru"))

    assert _value(captured.record, "--db-url") == (
        "postgresql+psycopg://radio:radio@127.0.0.1:5432/uirapuru"
    )


def test_without_a_backend_the_flag_is_not_sent(captured: _Captured) -> None:
    """A plan that names no board records the run and links nothing."""
    cli.main(_argv("--duration", "1"))

    assert "--backend" not in captured.record
    assert "--mode" not in captured.record
