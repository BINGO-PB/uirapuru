"""src/uirapuru_catalog/tests/test_verify.py

``catalog verify``: the difference between a catalog that *claims* something and
a catalog that *proves* it.

The behaviours asserted here are the ones an archive depends on: a mismatch is
reported and never silently repaired, a missing hash can be filled on explicit
request, and a derived cache that drifts from its source is flagged.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.paths import repository_root
from uirapuru_catalog.application.verify import verify_products
from uirapuru_catalog.domain.enums import HashStatus, ProductKind
from uirapuru_catalog.domain.models import (
    BackendModeDraft,
    ConfigProfileDraft,
    ControlSoftwareDraft,
    FirmwareImageDraft,
    ProductDraft,
    RegisterMapDraft,
    RunDraft,
)

CLOSE = datetime(2026, 9, 20, 10, 1, tzinfo=UTC)


def _register(catalog: SqlCatalog, path: Path, digest: str, kind: ProductKind) -> int:
    product = catalog.register_product(
        run_name="first_light",
        draft=ProductDraft(
            kind=kind,
            name=path.name,
            path=str(path),
            sha256=digest,
            size_bytes=path.stat().st_size,
        ),
    )
    return product.id


def test_verify_ok(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run()
    path, digest = make_file("first_light.hdf", b"content")
    _register(catalog, path, digest, ProductKind.SDHDF)

    report = verify_products(catalog)

    assert report.ok
    # one product check plus the run-cache cross-check of the same run
    assert report.by_status == {HashStatus.OK: 2}
    assert {check.kind for check in report.checks} == {"sdhdf", "run_cache"}
    assert report.rehashed == 0


def test_verify_reports_a_missing_file(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run()
    path, digest = make_file("gone.hdf", b"content")
    _register(catalog, path, digest, ProductKind.SDHDF)
    path.unlink()

    report = verify_products(catalog)

    assert not report.ok
    assert report.checks[0].status is HashStatus.MISSING
    assert report.checks[0].actual_sha256 is None


def test_verify_reports_a_mismatch_and_never_rewrites_the_record(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run()
    path, digest = make_file("first_light.hdf", b"original")
    _register(catalog, path, digest, ProductKind.SDHDF)
    path.write_bytes(b"tampered")

    report = verify_products(catalog, rehash=True)

    assert not report.ok
    assert report.checks[0].status is HashStatus.MISMATCH
    assert report.rehashed == 0
    # The recorded value is evidence: it is not overwritten by the new one.
    assert catalog.list_products(run_name="first_light")[0].sha256 == digest


def test_verify_fills_a_missing_hash_only_with_rehash(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run()
    path, _ = make_file("unhashed.hdf", b"unhashed-bytes")
    product_id = _register(catalog, path, "", ProductKind.SDHDF)

    without = verify_products(catalog)

    assert without.checks[0].status is HashStatus.UNVERIFIED
    assert not without.ok

    with_rehash = verify_products(catalog, rehash=True)

    assert with_rehash.ok
    assert with_rehash.rehashed == 1
    assert catalog.list_products(run_name="first_light")
    stored = [item for item in catalog.list_products() if item.id == product_id][0]
    assert stored.sha256 == with_rehash.checks[0].actual_sha256
    assert stored.size_bytes == len(b"unhashed-bytes")


def test_verify_flags_a_drifting_run_cache(
    catalog: SqlCatalog,
    open_run: Callable[..., int],
    make_file: Callable[..., tuple[Path, str]],
) -> None:
    open_run()
    path, digest = make_file("first_light.hdf", b"content")
    catalog.close_run(
        name="first_light",
        utc_end=CLOSE,
        products=[
            ProductDraft(
                kind=ProductKind.SDHDF,
                name=path.name,
                path=str(path),
                sha256=digest,
                size_bytes=path.stat().st_size,
            )
        ],
    )
    with catalog.engine.begin() as connection:
        connection.execute(text("UPDATE session_run SET sdhdf_sha256 = 'deadbeef'"))

    report = verify_products(catalog)
    cache_checks = [check for check in report.checks if check.kind == "run_cache"]

    assert len(cache_checks) == 1
    assert cache_checks[0].status is HashStatus.MISMATCH
    assert not report.ok


def test_verify_without_checks_reports_nothing(catalog: SqlCatalog) -> None:
    report = verify_products(catalog)

    assert report.checks == ()
    assert report.ok


def _design(catalog: SqlCatalog, facility_id: int, tmp_path: Path) -> dict[str, Path | int]:
    """Register a synthetic design with real files; return its paths and mode id."""
    artifacts = {
        "bitstream": tmp_path / "design.fpg",
        "doc": tmp_path / "design.yaml",
        "script": tmp_path / "design.py",
        "profile": tmp_path / "design.config.yaml",
    }
    artifacts["bitstream"].write_bytes(b"firmware")
    artifacts["doc"].write_text("# registers\n", encoding="utf-8")
    artifacts["script"].write_text("#!/usr/bin/env python2.7\n", encoding="utf-8")
    artifacts["profile"].write_text("adc:\n  data_mode: adc\n", encoding="utf-8")

    firmware = catalog.register_firmware(
        FirmwareImageDraft(
            name="design",
            path=str(artifacts["bitstream"]),
            sha256=sha256_file(artifacts["bitstream"]),
        )
    )
    catalog.register_register_map(
        RegisterMapDraft(
            firmware_sha256=firmware.sha256,
            path=str(artifacts["doc"]),
            sha256=sha256_file(artifacts["doc"]),
        )
    )
    software = catalog.register_control_software(
        ControlSoftwareDraft(
            name="design",
            path=str(artifacts["script"]),
            sha256=sha256_file(artifacts["script"]),
        )
    )
    catalog.register_config_profile(
        ConfigProfileDraft(
            name="design",
            path=str(artifacts["profile"]),
            sha256=sha256_file(artifacts["profile"]),
            values={"adc": {"data_mode": "adc"}},
        )
    )
    mode = catalog.define_backend_mode(
        BackendModeDraft(
            facility_id=facility_id,
            name="design",
            firmware_sha256=firmware.sha256,
            register_map_sha256="",
            control_software_sha256=software.sha256,
            profiles=("design",),
        )
    )
    return {**artifacts, "mode_id": mode.id}


def _close_with_sdhdf(
    catalog: SqlCatalog, *, facility_id: int, mode_id: int, path: Path, digest: str
) -> None:
    catalog.open_run(RunDraft(name="obs", facility_id=facility_id, mode_id=mode_id))
    catalog.close_run(
        name="obs",
        utc_end=CLOSE,
        products=[
            ProductDraft(
                kind=ProductKind.SDHDF,
                name=path.name,
                path=str(path),
                sha256=digest,
                size_bytes=path.stat().st_size,
            )
        ],
    )


def test_verify_checks_the_artefacts_a_mode_declares(
    catalog: SqlCatalog,
    facility_id: int,
    make_file: Callable[..., tuple[Path, str]],
    tmp_path: Path,
) -> None:
    """A register map edited after the session is exactly what must be caught."""
    design = _design(catalog, facility_id, tmp_path)
    path, digest = make_file("obs.hdf", b"data")
    _close_with_sdhdf(
        catalog,
        facility_id=facility_id,
        mode_id=int(design["mode_id"]),
        path=path,
        digest=digest,
    )

    report = verify_products(catalog)

    assert report.ok
    assert {"firmware", "register_map", "control_software", "config_profile"} <= {
        check.kind for check in report.checks
    }

    doc = design["doc"]
    assert isinstance(doc, Path)
    doc.write_text("# registers, edited after the fact\n", encoding="utf-8")
    changed = verify_products(catalog)

    assert not changed.ok
    assert [check.kind for check in changed.checks if check.status is HashStatus.MISMATCH] == [
        "register_map"
    ]
    assert [check.kind for check in changed.checks if check.status is HashStatus.OK] == [
        "sdhdf",
        "run_cache",
        "firmware",
        "control_software",
        "config_profile",
    ]


def test_verify_reports_a_missing_artefact(
    catalog: SqlCatalog,
    facility_id: int,
    make_file: Callable[..., tuple[Path, str]],
    tmp_path: Path,
) -> None:
    """A bitstream that is no longer where it was recorded is reported, not ignored."""
    design = _design(catalog, facility_id, tmp_path)
    path, digest = make_file("obs.hdf", b"data")
    _close_with_sdhdf(
        catalog,
        facility_id=facility_id,
        mode_id=int(design["mode_id"]),
        path=path,
        digest=digest,
    )
    bitstream = design["bitstream"]
    assert isinstance(bitstream, Path)
    bitstream.unlink()

    report = verify_products(catalog)

    missing = [check for check in report.checks if check.status is HashStatus.MISSING]
    assert [check.kind for check in missing] == ["firmware"]
    assert not report.ok


def test_verify_resolves_an_artefact_recorded_relative_to_the_repository(
    catalog: SqlCatalog,
    facility_id: int,
    open_run: Callable[..., int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A relative path is read from the tree, never from the working directory.

    This is the ``missing`` the acquisition machine reported for a design that
    was registered on the workstation: the same commit lives at another absolute
    path there, so a bitstream recorded as an absolute path of one machine
    exists only on that machine. Recorded relative to the tree, the row means
    the same thing in both.
    """
    relative = "src/uirapuru_catalog/pyproject.toml"
    document = repository_root() / relative
    register_doc = tmp_path / "design.yaml"
    register_doc.write_text("# registers\n", encoding="utf-8")
    script = tmp_path / "design.py"
    script.write_text("#!/usr/bin/env python2.7\n", encoding="utf-8")

    firmware = catalog.register_firmware(
        FirmwareImageDraft(name="design", path=relative, sha256=sha256_file(document))
    )
    catalog.register_register_map(
        RegisterMapDraft(
            firmware_sha256=firmware.sha256,
            path=str(register_doc),
            sha256=sha256_file(register_doc),
        )
    )
    software = catalog.register_control_software(
        ControlSoftwareDraft(name="design", path=str(script), sha256=sha256_file(script))
    )
    mode = catalog.define_backend_mode(
        BackendModeDraft(
            facility_id=facility_id,
            name="design",
            firmware_sha256=firmware.sha256,
            register_map_sha256="",
            control_software_sha256=software.sha256,
            profiles=(),
        )
    )
    open_run(mode_id=mode.id)
    sdhdf = tmp_path / "first_light.hdf"
    sdhdf.write_bytes(b"content")
    catalog.close_run(
        name="first_light",
        utc_end=CLOSE,
        products=[
            ProductDraft(
                kind=ProductKind.SDHDF,
                name=sdhdf.name,
                path=str(sdhdf),
                sha256=sha256_file(sdhdf),
                size_bytes=sdhdf.stat().st_size,
            )
        ],
    )

    # a working directory that is not the repository: only the root finds it
    monkeypatch.chdir(tmp_path)

    report = verify_products(catalog)

    firmware_checks = [check for check in report.checks if check.kind == "firmware"]
    assert firmware_checks, "the mode's artefacts were not checked"
    assert firmware_checks[0].status is HashStatus.OK
    assert report.ok
