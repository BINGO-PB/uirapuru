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

from sqlalchemy import text

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.application.verify import verify_products
from uirapuru_catalog.domain.enums import HashStatus, ProductKind
from uirapuru_catalog.domain.models import ProductDraft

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
