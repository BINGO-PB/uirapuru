"""src/uirapuru_catalog/tests/test_catalog_inventory.py

The hardware side of the catalog (ADR-0011 §3): antennas, feeds, receivers,
backends and hosts — what the installation *is*, as opposed to what it recorded.

The rule under test is what makes an inventory trustworthy: registering again
**completes** what is missing and never rewrites what is already recorded. A
typo is corrected by an explicit edit, not by running ``add`` a second time.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.domain.enums import BackendModel, HostRole, MountType


def test_inventory_rows_are_created_and_listed(catalog: SqlCatalog, facility_id: int) -> None:
    antenna = catalog.ensure_antenna(
        facility_id=facility_id,
        name="UIRAPURU-3.2",
        mount_type=MountType.FIXED,
        aperture_m=3.2,
        feed_count=1,
    )
    feed = catalog.ensure_feed(antenna_id=antenna.id, label="HORN_01")
    receiver = catalog.ensure_receiver(
        facility_id=facility_id,
        name="UIRAPURU_REC_01",
        antenna_id=antenna.id,
        band_label="band_0",
        polarisation_type="HH+VV",
        n_feeds=1,
        n_polarisations=2,
        tsys_k=25.0,
    )
    backend = catalog.ensure_backend(
        facility_id=facility_id,
        name="skarab_01",
        model=BackendModel.SKARAB,
        serial="SKARAB-01",
        hw_platform="SKARAB:xc7vx690t",
        adc_variant="ddc",
        connection_type="40GbE",
    )
    host = catalog.ensure_host(
        facility_id=facility_id,
        hostname="bingo-01",
        role=HostRole.CONTROL,
        ip_1gbe="10.0.0.7",
    )

    assert antenna.mount_type == "fixed"
    assert antenna.aperture_m == 3.2
    assert feed.antenna_id == antenna.id
    assert feed.active is True
    assert receiver.antenna_id == antenna.id
    assert receiver.n_polarisations == 2
    assert backend.model == "skarab"
    assert backend.hw_platform == "SKARAB:xc7vx690t"
    assert host.role == "control"
    assert [item.name for item in catalog.list_antennas(facility_id=facility_id)] == [
        "UIRAPURU-3.2"
    ]
    assert [item.name for item in catalog.list_receivers()] == ["UIRAPURU_REC_01"]
    assert [item.name for item in catalog.list_backends()] == ["skarab_01"]
    assert [item.hostname for item in catalog.list_hosts()] == ["bingo-01"]


def test_registration_completes_but_never_overwrites(catalog: SqlCatalog, facility_id: int) -> None:
    first = catalog.ensure_backend(facility_id=facility_id, name="skarab_01", serial="SKARAB-01")

    second = catalog.ensure_backend(
        facility_id=facility_id,
        name="skarab_01",
        serial="SKARAB-99",  # a different value must not overwrite the record
        adc_variant="ddc",  # a missing value must be filled in
    )

    assert second.id == first.id
    assert second.serial == "SKARAB-01"
    assert second.adc_variant == "ddc"
    assert len(catalog.list_backends()) == 1


def test_receiver_registration_is_idempotent(catalog: SqlCatalog, facility_id: int) -> None:
    """The *current* receiver is the one without ``valid_to``, and it is one row."""
    first = catalog.ensure_receiver(facility_id=facility_id, name="UIRAPURU_REC_01", tsys_k=25.0)

    second = catalog.ensure_receiver(
        facility_id=facility_id, name="UIRAPURU_REC_01", n_polarisations=2
    )

    assert second.id == first.id
    assert second.tsys_k == 25.0
    assert second.n_polarisations == 2
    assert len(catalog.list_receivers()) == 1


def test_feed_is_unique_per_antenna(catalog: SqlCatalog, facility_id: int) -> None:
    antenna = catalog.ensure_antenna(facility_id=facility_id, name="UIRAPURU-3.2")

    first = catalog.ensure_feed(antenna_id=antenna.id, label="beam_0")
    second = catalog.ensure_feed(antenna_id=antenna.id, label="beam_0", position_x_m=0.5)

    assert second.id == first.id
    assert second.position_x_m == 0.5


def test_inventory_is_facility_scoped(catalog: SqlCatalog, facility_id: int) -> None:
    site = catalog.ensure_site(
        name="Outro",
        latitude_deg=0.0,
        longitude_deg=0.0,
        elevation_m=0.0,
        timezone="UTC",
    )
    other = catalog.ensure_facility(site_id=site.id, name="BINGO")
    catalog.ensure_backend(facility_id=facility_id, name="skarab_01")
    catalog.ensure_backend(facility_id=other.id, name="skarab_02")

    assert [item.name for item in catalog.list_backends(facility_id=facility_id)] == ["skarab_01"]
    assert [item.name for item in catalog.list_backends(facility_id=other.id)] == ["skarab_02"]
    assert [item.name for item in catalog.list_backends()] == ["skarab_01", "skarab_02"]
