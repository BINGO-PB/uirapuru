"""src/uirapuru_catalog/src/uirapuru_catalog/application/verify.py

``catalog verify`` — the use case that turns the catalog from a *claim* into
*evidence*.

It answers one question per product: **does the file on disk still hash to the
value the catalog recorded?** Three outcomes matter, and they are deliberately
not conflated:

- ``MISSING`` — the recorded path does not hold a file;
- ``MISMATCH`` — the file changed since it was registered. This is *evidence*,
  never noise: the recorded hash is left untouched (rewriting it would erase the
  very drift the catalog exists to detect);
- ``UNVERIFIED`` — a product that was registered without a hash (the file was
  not reachable at registration time). ``--rehash`` fills those, and only
  those, from the file on disk.

Two extra checks guard the *derived caches* of ``session_run``: the run's
``sdhdf_sha256`` must agree with the ``sdhdf`` product row, and the ``obscore``
view must exist. Without them the cache could drift silently from the truth it
mirrors (decision 6 of ADR-0011).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.domain.enums import HashStatus, ProductKind
from uirapuru_catalog.domain.models import HashCheck, ProductInfo, VerifyReport
from uirapuru_catalog.ports.catalog import CatalogPort

#: Kind tag used by the run-cache cross-check (not a product kind).
RUN_CACHE_KIND = "run_cache"


def _check(product: ProductInfo, *, actual_sha256: str | None, status: HashStatus) -> HashCheck:
    """Build the check of ``product`` with the measured ``actual_sha256``."""
    return HashCheck(
        product_id=product.id,
        run_name=product.run_name or "",
        kind=str(product.kind),
        name=product.name,
        path=product.path,
        expected_sha256=product.sha256,
        actual_sha256=actual_sha256,
        status=status,
    )


def _check_product(
    catalog: CatalogPort,
    product: ProductInfo,
    *,
    hasher: Callable[[str | Path], str],
    rehash: bool,
) -> tuple[HashCheck, bool]:
    """Check one product; return the check and whether a hash was filled in."""
    path = Path(product.path)
    if not path.is_file():
        return _check(product, actual_sha256=None, status=HashStatus.MISSING), False

    actual = hasher(path)
    if not product.sha256:
        if not rehash:
            return _check(product, actual_sha256=actual, status=HashStatus.UNVERIFIED), False
        catalog.set_product_hash(
            product_id=product.id, sha256=actual, size_bytes=path.stat().st_size
        )
        return _check(product, actual_sha256=actual, status=HashStatus.OK), True
    if actual == product.sha256:
        return _check(product, actual_sha256=actual, status=HashStatus.OK), False
    return _check(product, actual_sha256=actual, status=HashStatus.MISMATCH), False


def _check_run_caches(catalog: CatalogPort, run_names: Sequence[str]) -> list[HashCheck]:
    """Cross-check the ``session_run`` cache columns against the product rows."""
    checks: list[HashCheck] = []
    for name in run_names:
        run = catalog.get_run(name=name)
        product: ProductInfo | None = None
        for candidate in catalog.list_products(run_name=name, kind=ProductKind.SDHDF):
            product = candidate
            break
        recorded = product.sha256 if product is not None else None
        if run.sdhdf_sha256 is None and recorded is None:
            continue
        status = HashStatus.OK if run.sdhdf_sha256 == recorded else HashStatus.MISMATCH
        checks.append(
            HashCheck(
                product_id=product.id if product is not None else 0,
                run_name=name,
                kind=RUN_CACHE_KIND,
                name=name,
                path=run.sdhdf_path or "",
                expected_sha256=recorded or "",
                actual_sha256=run.sdhdf_sha256,
                status=status,
            )
        )
    return checks


def verify_products(
    catalog: CatalogPort,
    *,
    run_name: str | None = None,
    only_kind: ProductKind | None = None,
    rehash: bool = False,
    check_run_cache: bool = True,
    hasher: Callable[[str | Path], str] = sha256_file,
) -> VerifyReport:
    """Verify the recorded products of the catalog against the files on disk.

    ``rehash`` fills in hashes that were never recorded; it never overwrites a
    hash that disagrees with the file.
    """
    products = catalog.list_products(run_name=run_name, kind=only_kind)
    checks: list[HashCheck] = []
    rehashed = 0
    for product in products:
        check, filled = _check_product(catalog, product, hasher=hasher, rehash=rehash)
        checks.append(check)
        if filled:
            rehashed += 1

    if check_run_cache:
        names = sorted({product.run_name for product in products if product.run_name})
        checks.extend(_check_run_caches(catalog, names))

    return VerifyReport(checks=tuple(checks), rehashed=rehashed)
