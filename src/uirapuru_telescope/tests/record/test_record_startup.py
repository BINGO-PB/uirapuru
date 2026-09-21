"""src/uirapuru_telescope/tests/record/test_record_startup.py

The recorder's start-up contract: the stop handlers are installed **before**
the slow part.

Connecting to the catalog (engine + schema provisioning) and creating the
SDHDF file take seconds on the first run of a database. A ``SIGTERM`` arriving
in that window used to hit the default action: the process died with no output
and no file, losing the recording without a trace.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import signal
from pathlib import Path

import pytest

import uirapuru_record.uirapuru_record as record


def _metadata(tmp_path: Path) -> Path:
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps({"observation": {"OBSERVER": "operator"}}))
    return path


def test_force_and_append_are_mutually_exclusive() -> None:
    """Two ways of not refusing the file: asking for both is a contradiction."""
    with pytest.raises(SystemExit):
        record.build_parser().parse_args(  # type: ignore[attr-defined]
            ["--output", "obs.hdf", "--metadata", "m.json", "--force", "--append"]
        )


def test_payload_products_default_to_the_whole_correlation_set() -> None:
    """The names the file declares default to what the receiver forwards.

    The recorder is told *which* products the stream carries; the frames tell it
    how many actually arrived, and the sink only names the product axis when the
    two agree (see ``adapters/sdhdf_writer.py``).
    """
    assert record._parse_products("all") == ("xx", "yy", "re_xy", "im_xy")  # type: ignore[attr-defined]
    assert record._parse_products(None) == ("xx", "yy", "re_xy", "im_xy")  # type: ignore[attr-defined]
    assert record._parse_products("xx") == ("xx",)  # type: ignore[attr-defined]
    assert record._parse_products("re_xy, xx") == ("re_xy", "xx")  # type: ignore[attr-defined]
    assert record._parse_products("flat") == ("flat",)  # type: ignore[attr-defined]


def test_stop_handlers_exist_before_the_catalog_is_built(
    tmp_path: Path, monkeypatch: object
) -> None:
    """The handler is in place by the time the slow work starts."""
    seen: dict[str, object] = {}

    def fake_registrar(cfg: dict[str, object], *, log: object = None) -> tuple[None, str]:
        seen["handler"] = signal.getsignal(signal.SIGTERM)
        return None, "stub"

    monkeypatch.setattr(record, "_build_registrar", fake_registrar)  # type: ignore[attr-defined]

    code = record.main(
        [
            "--output",
            str(tmp_path / "obs.hdf"),
            "--metadata",
            str(_metadata(tmp_path)),
            "--duration",
            "0.5",
            "--nchannels",
            "64",
        ]
    )

    # nothing arrived on the socket, so the recording is closed as aborted and
    # the status says so -- the point here is only that the file exists at all
    assert code == record.EXIT_NOTHING_RECORDED  # type: ignore[attr-defined]
    assert callable(seen["handler"]), (
        "SIGTERM was still in its default state when the catalog was built"
    )
    assert (tmp_path / "obs.hdf").is_file()


def test_a_stop_during_startup_still_writes_the_file(tmp_path: Path, monkeypatch: object) -> None:
    """A stop requested before the sink exists is honoured, not dropped."""
    original = record._build_registrar  # type: ignore[attr-defined]

    def slow_registrar(cfg: dict[str, object], *, log: object = None) -> tuple[object, str]:
        # the process is asked to stop while it is still starting up
        import os

        os.kill(os.getpid(), signal.SIGTERM)
        return original(cfg, log=log)

    monkeypatch.setattr(record, "_build_registrar", slow_registrar)  # type: ignore[attr-defined]

    code = record.main(
        [
            "--output",
            str(tmp_path / "obs.hdf"),
            "--metadata",
            str(_metadata(tmp_path)),
            "--duration",
            "5",
            "--nchannels",
            "64",
        ]
    )

    assert code == record.EXIT_NOTHING_RECORDED  # type: ignore[attr-defined]
    assert (tmp_path / "obs.hdf").is_file(), "the stop during startup lost the recording"
