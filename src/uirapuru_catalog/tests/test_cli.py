"""src/uirapuru_catalog/tests/test_cli.py

The operator path: provision, fill the inventory, drive a run, verify. If these
fail, the catalog is only usable from Python — which is not the point of a
catalog.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from uirapuru_catalog.cli.main import app

runner = CliRunner()

PLAN = """
version = "1.0"

[session]
name = "uirapuru_first_light"

[acquisition]
device_profile = "uirapuru_decimation8_1k"
source = "spead"
"""


def _init(db_url: str) -> None:
    result = runner.invoke(app, ["db", "init", "--db-url", db_url])
    assert result.exit_code == 0, result.output


def test_db_init_and_status(db_url: str) -> None:
    result = runner.invoke(app, ["db", "status", "--db-url", db_url])
    assert result.exit_code == 1
    assert "schema is NOT ready" in result.output

    _init(db_url)
    result = runner.invoke(app, ["db", "status", "--db-url", db_url])

    assert result.exit_code == 0
    assert "schema is ready" in result.output
    assert "obscore" in result.output


def test_db_upgrade(db_url: str) -> None:
    result = runner.invoke(app, ["db", "upgrade", "--db-url", db_url])

    assert result.exit_code == 0, result.output
    assert "at head" in result.output

    result = runner.invoke(app, ["db", "status", "--db-url", db_url])
    assert result.exit_code == 0
    assert "schema is ready" in result.output


def test_full_operator_flow(db_url: str, tmp_path: Path) -> None:
    _init(db_url)
    assert (
        runner.invoke(
            app,
            [
                "add",
                "site",
                "--name",
                "Uirapuru",
                "--latitude",
                "-7.27",
                "--longitude",
                "-36.83",
                "--elevation",
                "550",
                "--db-url",
                db_url,
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            [
                "add",
                "facility",
                "--name",
                "Uirapuru",
                "--site-id",
                "1",
                "--db-url",
                db_url,
            ],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            [
                "add",
                "person",
                "--full-name",
                "Luciano Barosi",
                "--email",
                "lbarosi@example.org",
                "--db-url",
                db_url,
            ],
        ).exit_code
        == 0
    )

    plan = tmp_path / "observation.toml"
    plan.write_text(PLAN)
    opened = runner.invoke(
        app,
        [
            "run",
            "open",
            "--name",
            "first_light",
            "--facility-id",
            "1",
            "--plan",
            str(plan),
            "--observer-id",
            "1",
            "--db-url",
            db_url,
        ],
    )
    assert opened.exit_code == 0, opened.output
    assert "plan=" in opened.output

    passed = runner.invoke(
        app,
        [
            "run",
            "pass",
            "--run",
            "first_light",
            "--ordinal",
            "1",
            "--kind",
            "sky",
            "--duration-s",
            "12",
            "--source",
            "spead",
            "--db-url",
            db_url,
        ],
    )
    assert passed.exit_code == 0, passed.output
    assert "kind=sky" in passed.output

    product = tmp_path / "first_light.hdf"
    product.write_bytes(b"sdhdf-bytes")
    closed = runner.invoke(
        app,
        [
            "run",
            "close",
            "--run",
            "first_light",
            "--product",
            f"sdhdf:{product}",
            "--host",
            "bingo-02",
            "--db-url",
            db_url,
        ],
    )
    assert closed.exit_code == 0, closed.output

    runs = runner.invoke(app, ["runs", "--db-url", db_url])
    assert runs.exit_code == 0
    assert "first_light" in runs.output

    shown = runner.invoke(app, ["run", "show", "--run", "first_light", "--db-url", db_url])
    assert shown.exit_code == 0
    assert "pass 1: first_light" in shown.output
    assert "product sdhdf" in shown.output

    verified = runner.invoke(app, ["verify", "--db-url", db_url])
    assert verified.exit_code == 0, verified.output
    # one product check + the run-cache cross-check of the same run
    assert "ok=2" in verified.output


def test_verify_fails_when_a_product_disappears(db_url: str, tmp_path: Path) -> None:
    _init(db_url)
    runner.invoke(
        app,
        [
            "add",
            "site",
            "--name",
            "Uirapuru",
            "--latitude",
            "-7.27",
            "--longitude",
            "-36.83",
            "--elevation",
            "550",
            "--db-url",
            db_url,
        ],
    )
    runner.invoke(
        app,
        ["add", "facility", "--name", "Uirapuru", "--site-id", "1", "--db-url", db_url],
    )
    runner.invoke(app, ["run", "open", "--name", "s1", "--facility-id", "1", "--db-url", db_url])
    product = tmp_path / "gone.hdf"
    product.write_bytes(b"data")
    runner.invoke(
        app,
        [
            "run",
            "close",
            "--run",
            "s1",
            "--product",
            f"sdhdf:{product}",
            "--db-url",
            db_url,
        ],
    )
    product.unlink()

    result = runner.invoke(app, ["verify", "--db-url", db_url])

    assert result.exit_code == 1
    assert "missing" in result.output


def test_closing_a_closed_run_is_refused(db_url: str, tmp_path: Path) -> None:
    _init(db_url)
    runner.invoke(
        app,
        [
            "add",
            "site",
            "--name",
            "Uirapuru",
            "--latitude",
            "-7.27",
            "--longitude",
            "-36.83",
            "--elevation",
            "550",
            "--db-url",
            db_url,
        ],
    )
    runner.invoke(
        app,
        ["add", "facility", "--name", "Uirapuru", "--site-id", "1", "--db-url", db_url],
    )
    runner.invoke(app, ["run", "open", "--name", "s1", "--facility-id", "1", "--db-url", db_url])
    product = tmp_path / "s1.hdf"
    product.write_bytes(b"data")
    runner.invoke(
        app,
        [
            "run",
            "close",
            "--run",
            "s1",
            "--product",
            f"sdhdf:{product}",
            "--db-url",
            db_url,
        ],
    )

    result = runner.invoke(app, ["run", "close", "--run", "s1", "--db-url", db_url])

    assert result.exit_code == 1
    assert "refused" in result.output


def test_inventory_commands(db_url: str) -> None:
    """The hardware side is reachable from the CLI, and re-running it is safe."""
    _init(db_url)
    runner.invoke(
        app,
        [
            "add",
            "site",
            "--name",
            "Uirapuru",
            "--latitude",
            "-7.27",
            "--longitude",
            "-36.83",
            "--elevation",
            "550",
            "--db-url",
            db_url,
        ],
    )
    runner.invoke(
        app,
        ["add", "facility", "--name", "Uirapuru", "--site-id", "1", "--db-url", db_url],
    )

    antenna = runner.invoke(
        app,
        [
            "add",
            "antenna",
            "--facility-id",
            "1",
            "--name",
            "UIRAPURU-3.2",
            "--mount-type",
            "fixed",
            "--aperture-m",
            "3.2",
            "--db-url",
            db_url,
        ],
    )
    receiver = runner.invoke(
        app,
        [
            "add",
            "receiver",
            "--facility-id",
            "1",
            "--name",
            "UIRAPURU_REC_01",
            "--antenna-id",
            "1",
            "--band-label",
            "band_0",
            "--polarisation-type",
            "HH+VV",
            "--n-polarisations",
            "2",
            "--db-url",
            db_url,
        ],
    )
    backend = runner.invoke(
        app,
        [
            "add",
            "backend",
            "--facility-id",
            "1",
            "--name",
            "skarab_01",
            "--model",
            "skarab",
            "--serial",
            "SKARAB-01",
            "--db-url",
            db_url,
        ],
    )
    host = runner.invoke(
        app,
        [
            "add",
            "host",
            "--facility-id",
            "1",
            "--hostname",
            "bingo-01",
            "--role",
            "control",
            "--ip-1gbe",
            "10.0.0.7",
            "--db-url",
            db_url,
        ],
    )

    for result in (antenna, receiver, backend, host):
        assert result.exit_code == 0, result.output
    assert "antenna_id=1" in antenna.output
    assert "mount=fixed" in antenna.output

    listed = runner.invoke(app, ["inventory", "--db-url", db_url])

    assert listed.exit_code == 0, listed.output
    for expected in ("UIRAPURU-3.2", "UIRAPURU_REC_01", "skarab_01", "bingo-01"):
        assert expected in listed.output


def test_inventory_refuses_an_unknown_vocabulary(db_url: str) -> None:
    """A role outside the closed vocabulary is refused, before touching the DB."""
    _init(db_url)

    result = runner.invoke(
        app,
        ["add", "host", "--facility-id", "1", "--hostname", "x", "--role", "controle"],
    )

    assert result.exit_code != 0
    assert "unknown HostRole" in result.output
