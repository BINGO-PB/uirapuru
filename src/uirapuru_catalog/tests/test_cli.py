"""src/uirapuru_catalog/tests/test_cli.py

The operator path: provision, fill the inventory, drive a run, verify. If these
fail, the catalog is only usable from Python — which is not the point of a
catalog.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from uirapuru_catalog.application.hashing import sha256_file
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


def _design_files(tmp_path: Path, *, digest: str | None = None) -> dict[str, Path]:
    """Write a synthetic design: bitstream, documentation, script and profile."""
    bitstream = tmp_path / "design_x.fpg"
    bitstream.write_bytes(b"bitstream-bytes")
    document = {
        "firmware": {
            "name": "design_x",
            "file": {
                "path": str(bitstream),
                "size_bytes": 15,
                "md5": "d41d8cd98f00b204e9800998ecf8427e",
                "sha256": digest or sha256_file(bitstream),
            },
            "register_count": 1,
            "generator": "scripts/fpg_registers_doc.py",
            "generated_at": "2026-09-18 15:18:20",
        },
        "registers": {"clk_mhz": {"access": "read"}},
    }
    doc = tmp_path / "design_x.yaml"
    doc.write_text(yaml.safe_dump(document), encoding="utf-8")
    script = tmp_path / "design_x.py"
    script.write_text(
        "#!/usr/bin/env python2.7\nimport argparse\nparser.add_argument('--acquire')\n",
        encoding="utf-8",
    )
    profile = tmp_path / "design_x.config.yaml"
    profile.write_text("adc:\n  data_mode: adc\n", encoding="utf-8")
    return {"bitstream": bitstream, "doc": doc, "script": script, "profile": profile}


def test_import_design_then_list_artefacts_and_modes(db_url: str, tmp_path: Path) -> None:
    """One command imports the whole design; then it is answerable by hash."""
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
    files = _design_files(tmp_path)

    result = runner.invoke(
        app,
        [
            "import",
            "design",
            "--name",
            "design_x",
            "--facility-id",
            "1",
            "--doc",
            str(files["doc"]),
            "--script",
            str(files["script"]),
            "--config",
            str(files["profile"]),
            "--db-url",
            db_url,
        ],
    )

    assert result.exit_code == 0, result.output
    assert "firmware_id=1" in result.output
    assert "register_map_id=1" in result.output
    assert "mode_id=1" in result.output

    artefacts = runner.invoke(app, ["artefacts", "--db-url", db_url])
    modes = runner.invoke(app, ["modes", "--db-url", db_url])

    assert "firmware" in artefacts.output
    assert "script" in artefacts.output
    assert "profile" in artefacts.output
    assert "design_x" in modes.output
    assert sha256_file(files["bitstream"])[:12] in modes.output


def test_import_refuses_a_stale_document(db_url: str, tmp_path: Path) -> None:
    """A documentation that no longer matches its .fpg fails the import."""
    _init(db_url)
    files = _design_files(tmp_path, digest="a" * 64)

    result = runner.invoke(
        app, ["import", "firmware", "--doc", str(files["doc"]), "--db-url", db_url]
    )

    assert result.exit_code == 1
    assert "the bitstream changed" in result.output


#: A minimal session report: enough for the operator path to be exercised.
SESSION = {
    "script": "uirapuru_session",
    "status": "atencao",
    "acquisition": {
        "status": "parse_error",
        "exit_code": None,
        "error": "no JSON produced by uirapuru_acquire",
        "adc_configured": None,
        "spead_destinations": {"dest_ip": "10.10.20.1", "dest_port": "8512"},
        "stream": {"first": 8, "second": 7340},
        "warnings": ["acquisition json not found"],
    },
    "monitor": {"packets": 68451, "rate": "56.7 MB/s"},
}


def _facility(db_url: str) -> None:
    """Install the site and facility every run needs."""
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


def test_run_execution_detail_commands(db_url: str, tmp_path: Path) -> None:
    """Snapshot, report, pointing and environment are part of the operator path."""
    _init(db_url)
    _facility(db_url)
    opened = runner.invoke(
        app,
        [
            "run",
            "open",
            "--name",
            "first_light",
            "--facility-id",
            "1",
            "--db-url",
            db_url,
        ],
    )
    assert opened.exit_code == 0, opened.output
    assert (
        runner.invoke(
            app,
            [
                "run",
                "pass",
                "--run",
                "first_light",
                "--ordinal",
                "1",
                "--db-url",
                db_url,
            ],
        ).exit_code
        == 0
    )

    resolved = tmp_path / "resolved.json"
    resolved.write_text('{"decimation": 8}', encoding="utf-8")
    effective = tmp_path / "effective.json"
    effective.write_text('{"decimation": 8}', encoding="utf-8")
    report = tmp_path / "sessao_20260920T155546Z.json"
    report.write_text(json.dumps(SESSION), encoding="utf-8")
    document = tmp_path / "environment.json"
    document.write_text(
        json.dumps({"host": "bingo-02", "python": "3.12.3", "software": {"name": "session"}}),
        encoding="utf-8",
    )

    snapshot = runner.invoke(
        app,
        [
            "run",
            "snapshot",
            "--run",
            "first_light",
            "--resolved",
            str(resolved),
            "--effective",
            str(effective),
            "--source",
            "device_readback",
            "--db-url",
            db_url,
        ],
    )
    assert snapshot.exit_code == 0, snapshot.output
    assert "source=device_readback" in snapshot.output

    recorded = runner.invoke(
        app,
        [
            "run",
            "report",
            "--run",
            "first_light",
            "--path",
            str(report),
            "--db-url",
            db_url,
        ],
    )
    assert recorded.exit_code == 0, recorded.output
    assert "status=atencao" in recorded.output
    assert "rate=56.7 MB/s" in recorded.output

    pointing = runner.invoke(
        app,
        [
            "run",
            "pointing",
            "--run",
            "first_light",
            "--pass",
            "1",
            "--source",
            "tracker",
            "--utc",
            "2026-09-20T21:05:00Z",
            "--ra",
            "45.0",
            "--dec",
            "-7.5",
            "--db-url",
            db_url,
        ],
    )
    assert pointing.exit_code == 0, pointing.output
    assert "source=tracker" in pointing.output

    environment = runner.invoke(
        app,
        [
            "run",
            "environment",
            "--run",
            "first_light",
            "--json",
            str(document),
            "--probe",
            "--hdf",
            "1.14.5",
            "--db-url",
            db_url,
        ],
    )
    assert environment.exit_code == 0, environment.output
    assert "host=bingo-02" in environment.output
    assert "hdf5=1.14.5" in environment.output

    shown = runner.invoke(app, ["run", "show", "--run", "first_light", "--db-url", db_url])
    assert shown.exit_code == 0, shown.output
    assert "report atencao" in shown.output
    assert "pointing tracker" in shown.output
    assert "environment bingo-02" in shown.output
    assert "snapshot device_readback" in shown.output


def test_execution_detail_refusals(db_url: str, tmp_path: Path) -> None:
    _init(db_url)
    _facility(db_url)
    assert (
        runner.invoke(
            app,
            [
                "run",
                "open",
                "--name",
                "first_light",
                "--facility-id",
                "1",
                "--db-url",
                db_url,
            ],
        ).exit_code
        == 0
    )

    missing_run = runner.invoke(app, ["run", "pointing", "--run", "ghost", "--db-url", db_url])
    assert missing_run.exit_code == 1
    assert "refused" in missing_run.output

    unknown_pass = runner.invoke(
        app,
        ["run", "pointing", "--run", "first_light", "--pass", "9", "--db-url", db_url],
    )
    assert unknown_pass.exit_code == 1
    assert "no pass 9" in unknown_pass.output

    broken = tmp_path / "not-a-report.json"
    broken.write_text("[1, 2]", encoding="utf-8")
    refused = runner.invoke(
        app,
        [
            "run",
            "report",
            "--run",
            "first_light",
            "--path",
            str(broken),
            "--db-url",
            db_url,
        ],
    )
    assert refused.exit_code == 1
    assert "expected an object" in refused.output

    bad_source = runner.invoke(
        app,
        [
            "run",
            "snapshot",
            "--run",
            "first_light",
            "--resolved",
            str(broken),
            "--source",
            "guessed",
            "--db-url",
            db_url,
        ],
    )
    assert bad_source.exit_code == 2
