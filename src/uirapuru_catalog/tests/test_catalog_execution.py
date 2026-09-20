"""src/uirapuru_catalog/tests/test_catalog_execution.py

Execution detail (ADR-0011 §6): what was programmed on the board, what the
session reported, where it pointed and on what it ran.

Two behaviours are the point of this module. First, the *resolved* and the
*effective* configuration are different facts and both are kept, so "we asked for
X and the board shows Y" is representable. Second, a session that failed is the
interesting one: a report with a null block, or a document that only says
``status: atencao``, still has to be recordable.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlmodel import Session, select

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.adapters.sql.models import SessionReport
from uirapuru_catalog.application.environment import (
    EnvironmentError,
    load_environment,
    local_environment,
)
from uirapuru_catalog.application.hashing import sha256_text
from uirapuru_catalog.application.session_report import (
    SessionReportError,
    load_session_report,
)
from uirapuru_catalog.domain.enums import PassKind, PointingSource, SnapshotSource
from uirapuru_catalog.domain.models import (
    ConfigProfileDraft,
    ControlSoftwareDraft,
    EnvironmentDraft,
    PassDraft,
    PointingDraft,
    SessionReportDraft,
    SnapshotDraft,
)
from uirapuru_catalog.ports.catalog import UnknownArtifactError, UnknownRunError

#: A session that worked: the shape ``data/sessao_<UTC>.json`` has after a run.
SESSION_OK: dict[str, object] = {
    "script": "uirapuru_session",
    "status": "ok",
    "acquisition": {
        "status": "ok",
        "exit_code": 0,
        "error": None,
        "adc_configured": True,
        "adc_clock_source": "adc_clk",
        "adc_ddc_centre_freq_hz": 1120010375.9765625,
        "spead_destinations": {"dest_ip": "10.10.20.1", "dest_port": "8512"},
        "stream": {"register": "acc_cnt", "running": True, "first": 8, "second": 7340},
        "warnings": [],
    },
    "monitor": {"packets": 68451, "rate": "56.7 MB/s", "unidade": "MB"},
    "raw": {
        "acquisition_json": "/tmp/uirapuru_acq.json",
        "monitor_log": "/tmp/mon.log",
    },
}

#: A session that did not: the acquisition produced nothing to parse.
SESSION_FAILED: dict[str, object] = {
    "script": "uirapuru_session",
    "status": "atencao",
    "acquisition": {
        "status": "parse_error",
        "exit_code": None,
        "error": "no JSON produced by uirapuru_acquire",
        "adc_configured": None,
        "spead_destinations": {},
        "stream": {},
        "warnings": ["acquisition json not found"],
    },
    "monitor": {"packets": None, "rate": None},
    "raw": {"acquisition_json": "/tmp/missing.json"},
}


def _write(path: Path, document: dict[str, object]) -> Path:
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _register_script(catalog: SqlCatalog, name: str, content: str) -> str:
    """Register a control script; return its hash."""
    digest = sha256_text(content)
    catalog.register_control_software(
        ControlSoftwareDraft(name=name, path=f"/control/{name}.py", sha256=digest)
    )
    return digest


# --------------------------------------------------------------------------- #
# runtime snapshot
# --------------------------------------------------------------------------- #


def test_snapshot_keeps_the_intent_and_the_readback_apart(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()
    catalog.record_snapshot(
        run_name="first_light",
        draft=SnapshotDraft(
            resolved={"decimation": 8, "n_fft": 1024},
            effective={"decimation": 8, "n_fft": 4096},
        ),
    )

    newest = catalog.list_snapshots(run_name="first_light")[0]

    assert newest.source == SnapshotSource.MERGED
    assert newest.resolved == {"decimation": 8, "n_fft": 1024}
    assert newest.effective == {"decimation": 8, "n_fft": 4096}


def test_a_snapshot_without_a_readback_says_so(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    """No readback is a fact, not a hole: ``effective`` stays ``None``."""
    open_run()
    catalog.record_snapshot(run_name="first_light", draft=SnapshotDraft(resolved={"decimation": 8}))

    snapshot = catalog.list_snapshots(run_name="first_light")[0]

    assert snapshot.effective is None


def test_snapshots_are_listed_newest_first(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    """A re-upload inside one session leaves two snapshots; the newest wins."""
    open_run()
    catalog.record_snapshot(run_name="first_light", draft=SnapshotDraft(resolved={"decimation": 4}))
    catalog.record_snapshot(
        run_name="first_light",
        draft=SnapshotDraft(resolved={"decimation": 8}, source=SnapshotSource.DEVICE_READBACK),
    )

    snapshots = catalog.list_snapshots(run_name="first_light")

    assert [item.resolved["decimation"] for item in snapshots] == [8, 4]
    assert snapshots[0].source == SnapshotSource.DEVICE_READBACK


def test_snapshot_borrows_the_hash_of_the_registered_profile(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()
    digest = sha256_text("decimation: 8\n")
    catalog.register_config_profile(
        ConfigProfileDraft(
            name="uirapuru_decimation8_1k",
            path="/control/uirapuru_decimation8_1k.config.yaml",
            sha256=digest,
            values={"decimation": 8},
        )
    )

    snapshot = catalog.record_snapshot(
        run_name="first_light",
        draft=SnapshotDraft(resolved={"decimation": 8}, profile_name="uirapuru_decimation8_1k"),
    )

    assert snapshot.profile_id is not None
    assert snapshot.profile_sha256 == digest


def test_snapshot_refuses_an_unknown_profile(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()

    with pytest.raises(UnknownArtifactError):
        catalog.record_snapshot(
            run_name="first_light",
            draft=SnapshotDraft(resolved={}, profile_name="never-imported"),
        )


# --------------------------------------------------------------------------- #
# session report
# --------------------------------------------------------------------------- #


def test_session_report_records_the_facts_worth_querying(
    catalog: SqlCatalog, open_run: Callable[..., int], tmp_path: Path
) -> None:
    open_run()
    path = _write(tmp_path / "sessao_20260920T164343Z.json", SESSION_OK)

    info = catalog.add_session_report(run_name="first_light", draft=load_session_report(path).draft)

    assert info.status == "ok"
    assert info.exit_code == 0
    assert info.packets == 68451
    assert info.rate_mb_s == 56.7  # "56.7 MB/s" -> the amount, not the string


def test_session_report_keeps_the_whole_document(
    catalog: SqlCatalog, open_run: Callable[..., int], tmp_path: Path
) -> None:
    """The typed columns answer today's questions; ``raw`` keeps the rest."""
    open_run()
    path = _write(tmp_path / "sessao_20260920T164343Z.json", SESSION_OK)

    catalog.add_session_report(run_name="first_light", draft=load_session_report(path).draft)

    with Session(catalog.engine) as session:
        rows = session.exec(select(SessionReport)).all()
    assert len(rows) == 1
    assert rows[0].raw == SESSION_OK
    assert rows[0].spead_dest_port == 8512  # travels as a string in the report
    assert rows[0].acc_cnt_first == 8
    assert rows[0].acc_cnt_second == 7340
    assert rows[0].ddc_centre_freq_hz == pytest.approx(1120010375.9765625)


def test_a_failed_session_is_still_recordable(
    catalog: SqlCatalog, open_run: Callable[..., int], tmp_path: Path
) -> None:
    """A null block must not stop the report from being recorded."""
    open_run()
    path = _write(tmp_path / "sessao_20260920T155546Z.json", SESSION_FAILED)

    draft = load_session_report(path).draft
    info = catalog.add_session_report(run_name="first_light", draft=draft)

    assert info.status == "atencao"
    assert info.exit_code is None
    assert info.packets is None
    assert info.rate_mb_s is None
    assert draft.error == "no JSON produced by uirapuru_acquire"
    assert draft.warnings == ["acquisition json not found"]


def test_a_report_without_blocks_is_still_recordable(
    catalog: SqlCatalog, open_run: Callable[..., int], tmp_path: Path
) -> None:
    """Worst case: the session died before writing anything but its verdict."""
    open_run()
    path = _write(tmp_path / "sessao_20260920T155547Z.json", {"status": "atencao"})

    draft = load_session_report(path).draft

    assert draft.status == "atencao"
    assert draft.exit_code is None
    assert draft.adc_configured is None
    assert draft.raw == {"status": "atencao"}


def test_session_report_refuses_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SessionReportError):
        load_session_report(tmp_path / "nowhere.json")


def test_session_report_refuses_a_document_that_is_not_an_object(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sessao.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")

    with pytest.raises(SessionReportError):
        load_session_report(path)


def test_the_real_session_report_when_it_is_available() -> None:
    """The fixture shape was taken from these files; keep them readable."""
    reports = sorted((Path(__file__).resolve().parents[3] / "data").glob("sessao_*.json"))
    if not reports:
        pytest.skip("no data/sessao_*.json in this checkout")

    for path in reports:
        document = load_session_report(path)

        assert document.draft.sha256
        assert document.draft.raw is not None
        assert document.draft.status in {"ok", "atencao"}


# --------------------------------------------------------------------------- #
# pointing
# --------------------------------------------------------------------------- #


def test_pointing_is_resolved_to_its_pass(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()
    catalog.add_pass(
        run_name="first_light",
        draft=PassDraft(ordinal=1, name="first_light", kind=PassKind.SKY),
    )

    pointing = catalog.add_pointing(
        run_name="first_light",
        draft=PointingDraft(
            source=PointingSource.TRACKER,
            utc=datetime(2026, 9, 20, 21, 5, tzinfo=UTC),
            ordinal=1,
            ra_deg=45.0,
            dec_deg=-7.5,
            epoch="J2000",
        ),
    )

    assert pointing.pass_id is not None
    assert pointing.ra_deg == 45.0
    assert pointing.dec_deg == -7.5


def test_pointing_of_an_unknown_pass_is_refused(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()

    with pytest.raises(UnknownArtifactError):
        catalog.add_pointing(
            run_name="first_light",
            draft=PointingDraft(source=PointingSource.PLAN, ordinal=7),
        )


def test_pointing_is_listed_in_time_order(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()
    catalog.add_pointing(
        run_name="first_light",
        draft=PointingDraft(
            source=PointingSource.TRACKER, utc=datetime(2026, 9, 20, 21, 10, tzinfo=UTC)
        ),
    )
    catalog.add_pointing(
        run_name="first_light",
        draft=PointingDraft(
            source=PointingSource.PLAN, utc=datetime(2026, 9, 20, 21, 0, tzinfo=UTC)
        ),
    )

    sources = [item.source for item in catalog.list_pointing(run_name="first_light")]

    assert sources == [PointingSource.PLAN, PointingSource.TRACKER]


# --------------------------------------------------------------------------- #
# software environment
# --------------------------------------------------------------------------- #


def test_environment_links_the_registered_revision(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()
    digest = _register_script(catalog, "uirapuru_session", "print('configure')")

    environment = catalog.record_environment(
        run_name="first_light",
        draft=EnvironmentDraft(
            host="bingo-02",
            os="Ubuntu 24.04",
            python="3.12.3",
            acquisition_software_name="uirapuru_session",
            acquisition_software_hash=digest,
        ),
    )

    assert environment.acquisition_software_id is not None
    assert environment.acquisition_software_hash == digest
    assert environment.kernel is None


def test_environment_prefers_the_exact_revision(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    """The hash decides which revision ran, not the name of the newest one."""
    open_run()
    _register_script(catalog, "uirapuru_session", "first")
    second = _register_script(catalog, "uirapuru_session", "second")

    environment = catalog.record_environment(
        run_name="first_light",
        draft=EnvironmentDraft(
            acquisition_software_name="uirapuru_session",
            acquisition_software_hash=second,
        ),
    )

    scripts = catalog.list_control_software()
    exact = [script for script in scripts if script.sha256 == second]
    assert environment.acquisition_software_id == exact[0].id


def test_environment_tolerates_an_unregistered_script(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    """The version string is a fact of the run even when nothing was imported."""
    open_run()
    digest = sha256_text("never imported")

    environment = catalog.record_environment(
        run_name="first_light",
        draft=EnvironmentDraft(
            host="bingo-02",
            acquisition_software_name="uirapuru_session",
            acquisition_software_hash=digest,
        ),
    )

    assert environment.acquisition_software_id is None
    assert environment.acquisition_software_hash == digest


def test_environment_is_returned_for_the_run(
    catalog: SqlCatalog, open_run: Callable[..., int]
) -> None:
    open_run()
    assert catalog.get_environment(run_name="first_light") is None

    catalog.record_environment(
        run_name="first_light",
        draft=EnvironmentDraft(host="bingo-01", numpy_version="2.1.0"),
    )

    environment = catalog.get_environment(run_name="first_light")
    assert environment is not None
    assert environment.host == "bingo-01"
    assert environment.numpy_version == "2.1.0"


def test_environment_document_is_read_flat_or_nested(tmp_path: Path) -> None:
    nested = _write(
        tmp_path / "environment.json",
        {
            "host": "bingo-02",
            "environment": {"kernel": "6.8.0-41-generic", "hdf_version": "1.14.5"},
            "software": {"name": "uirapuru_session", "sha256": "ab" * 32},
        },
    )

    draft = load_environment(nested).draft

    assert draft.host == "bingo-02"
    assert draft.kernel == "6.8.0-41-generic"
    assert draft.hdf_version == "1.14.5"
    assert draft.acquisition_software_name == "uirapuru_session"
    assert draft.acquisition_software_hash == "ab" * 32


def test_environment_document_refuses_a_non_object(tmp_path: Path) -> None:
    path = tmp_path / "environment.json"
    path.write_text("42", encoding="utf-8")

    with pytest.raises(EnvironmentError):
        load_environment(path)


def test_local_probe_reports_this_host() -> None:
    draft = local_environment()

    assert draft.host
    assert draft.python
    assert draft.kernel
    assert draft.cpu


# --------------------------------------------------------------------------- #
# every execution detail needs a run
# --------------------------------------------------------------------------- #


def test_execution_detail_of_an_unknown_run_is_refused(catalog: SqlCatalog) -> None:
    with pytest.raises(UnknownRunError):
        catalog.list_snapshots(run_name="ghost")
    with pytest.raises(UnknownRunError):
        catalog.add_session_report(
            run_name="ghost",
            draft=SessionReportDraft(path="/tmp/ghost.json", sha256="0" * 64),
        )
    with pytest.raises(UnknownRunError):
        catalog.add_pointing(run_name="ghost", draft=PointingDraft(source=PointingSource.PLAN))
    with pytest.raises(UnknownRunError):
        catalog.record_environment(run_name="ghost", draft=EnvironmentDraft())
    with pytest.raises(UnknownRunError):
        catalog.get_environment(run_name="ghost")
