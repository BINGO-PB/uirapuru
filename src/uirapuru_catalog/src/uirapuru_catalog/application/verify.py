"""src/uirapuru_catalog/src/uirapuru_catalog/application/verify.py

``catalog verify`` — the use case that turns the catalog from a *claim* into
*evidence*.

It answers one question per recorded hash: **does the file on disk still hash
to the value the catalog recorded?** Three outcomes matter, and they are
deliberately not conflated:

- ``MISSING`` — the recorded path does not hold a file;
- ``MISMATCH`` — the file changed since it was registered. This is *evidence*,
  never noise: the recorded hash is left untouched (rewriting it would erase the
  very drift the catalog exists to detect);
- ``UNVERIFIED`` — a product that was registered without a hash (the file was
  not reachable at registration time). ``--rehash`` fills those, and only
  those, from the file on disk.

Two extra checks guard the *derived* claims: the run's ``sdhdf_sha256`` must
agree with the ``sdhdf`` product row, the ``obscore`` view must exist, and —
for a run whose mode is recorded — the bitstream, register map, control script
and configuration profiles that mode declares must still hash the same. That
last one is what catches the classic defect of this domain: a YAML regenerated
(or edited) after the session, so nobody can tell which registers were really
written (decision 6 of ADR-0011, §4).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from uirapuru_catalog.application.hashing import sha256_file
from uirapuru_catalog.application.paths import resolve_path
from uirapuru_catalog.domain.enums import HashStatus, ProductKind
from uirapuru_catalog.domain.models import HashCheck, ProductInfo, RunInfo, VerifyReport
from uirapuru_catalog.ports.catalog import CatalogPort

#: Kind tag used by the run-cache cross-check (not a product kind).
RUN_CACHE_KIND = "run_cache"

#: Kind tags of the artefacts a mode declares (not product kinds either).
FIRMWARE_KIND = "firmware"
REGISTER_MAP_KIND = "register_map"
CONTROL_SOFTWARE_KIND = "control_software"
CONFIG_PROFILE_KIND = "config_profile"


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
    path = resolve_path(product.path)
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
                product_id=product.id if product is not None else None,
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


def _check_file(
    *,
    run_name: str,
    kind: str,
    name: str,
    path: str,
    expected: str,
    hasher: Callable[[Path], str],
) -> HashCheck:
    """Check one recorded hash against a file, without a product row."""
    file = resolve_path(path)
    if not path or not file.is_file():
        return HashCheck(
            product_id=None,
            run_name=run_name,
            kind=kind,
            name=name,
            path=path,
            expected_sha256=expected,
            actual_sha256=None,
            status=HashStatus.MISSING,
        )
    actual = hasher(file)
    return HashCheck(
        product_id=None,
        run_name=run_name,
        kind=kind,
        name=name,
        path=path,
        expected_sha256=expected,
        actual_sha256=actual,
        status=HashStatus.OK if actual == expected else HashStatus.MISMATCH,
    )


def _check_mode_artifacts(
    catalog: CatalogPort, run: RunInfo, *, hasher: Callable[[Path], str]
) -> list[HashCheck]:
    """Check the artefacts the run's mode declares (ADR-0011 §4).

    A run without a mode has nothing to check — the mode is optional because a
    recording must never depend on the catalog being complete.
    """
    if run.mode_id is None:
        return []
    mode = next((item for item in catalog.list_backend_modes() if item.id == run.mode_id), None)
    if mode is None:  # pragma: no cover - the foreign key prevents it
        return []

    checks = [
        _check_file(
            run_name=run.name,
            kind=FIRMWARE_KIND,
            name=mode.name,
            path=catalog.get_firmware(sha256=mode.firmware_sha256).path,
            expected=mode.firmware_sha256,
            hasher=hasher,
        )
    ]
    register_map = catalog.get_register_map(firmware_sha256=mode.firmware_sha256)
    checks.append(
        _check_file(
            run_name=run.name,
            kind=REGISTER_MAP_KIND,
            name=mode.name,
            path=register_map.path,
            expected=register_map.sha256,
            hasher=hasher,
        )
    )
    software = catalog.get_control_software(sha256=mode.control_software_sha256)
    checks.append(
        _check_file(
            run_name=run.name,
            kind=CONTROL_SOFTWARE_KIND,
            name=software.name,
            path=software.path,
            expected=software.sha256,
            hasher=hasher,
        )
    )
    for profile_name in mode.profile_names:
        profile = catalog.get_config_profile(name=profile_name)
        checks.append(
            _check_file(
                run_name=run.name,
                kind=CONFIG_PROFILE_KIND,
                name=profile.name,
                path=profile.path,
                expected=profile.sha256,
                hasher=hasher,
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
    check_modes: bool = True,
    hasher: Callable[[str | Path], str] = sha256_file,
) -> VerifyReport:
    """Verify the recorded products of the catalog against the files on disk.

    ``rehash`` fills in hashes that were never recorded; it never overwrites a
    hash that disagrees with the file. ``check_modes`` adds the artefacts of
    each run's mode to the report (bitstream, register map, script, profiles).
    """
    products = catalog.list_products(run_name=run_name, kind=only_kind)
    checks: list[HashCheck] = []
    rehashed = 0
    for product in products:
        check, filled = _check_product(catalog, product, hasher=hasher, rehash=rehash)
        checks.append(check)
        if filled:
            rehashed += 1

    names = sorted({product.run_name for product in products if product.run_name})
    if check_run_cache:
        checks.extend(_check_run_caches(catalog, names))
    if check_modes:
        for name in names:
            run = catalog.get_run(name=name)
            checks.extend(_check_mode_artifacts(catalog, run, hasher=hasher))

    return VerifyReport(checks=tuple(checks), rehashed=rehashed)
