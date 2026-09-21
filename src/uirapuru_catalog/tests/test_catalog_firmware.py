"""src/uirapuru_catalog/tests/test_catalog_firmware.py

Mode definitions (ADR-0011 §4): the bitstream, its register documentation, the
control script, the configuration profiles, and the mode that binds them.

The question these tests keep asking is the one the catalog exists to answer:
*given a run, which bitstream produced it* — and the answer must not be a name
that could mean two different files.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.application.firmware_doc import (
    FirmwareDocError,
    describe_control_software,
    load_config_profile,
    load_firmware_doc,
)
from uirapuru_catalog.application.hashing import sha256_file, sha256_text
from uirapuru_catalog.domain.enums import RunStatus
from uirapuru_catalog.domain.models import (
    BackendModeDraft,
    ConfigProfileDraft,
    ControlSoftwareDraft,
    FirmwareImageDraft,
    RegisterMapDraft,
    RunDraft,
)
from uirapuru_catalog.ports.catalog import UnknownArtifactError

#: A design name used by the synthetic artefacts of this module.
_DESIGN = "design_x"


def _firmware_draft(bitstream: Path, digest: str, *, name: str = _DESIGN) -> FirmwareImageDraft:
    return FirmwareImageDraft(
        name=name,
        path=str(bitstream),
        sha256=digest,
        md5="d41d8cd98f00b204e9800998ecf8427e",
        size_bytes=bitstream.stat().st_size,
        hw_sys="SKARAB:xc7vx690t",
        yellow_blocks={"xps:sw_reg": 2},
        design={"hw_sys": "SKARAB:xc7vx690t"},
    )


def _register_artefacts(catalog: SqlCatalog, tmp_path: Path) -> tuple[str, str, str]:
    """Register a whole synthetic design; return ``(firmware, script, profile)`` hashes."""
    bitstream = tmp_path / f"{_DESIGN}.fpg"
    bitstream.write_bytes(b"bitstream-bytes")
    firmware = catalog.register_firmware(_firmware_draft(bitstream, sha256_file(bitstream)))
    catalog.register_register_map(
        RegisterMapDraft(
            firmware_sha256=firmware.sha256,
            path=str(tmp_path / f"{_DESIGN}.yaml"),
            sha256=sha256_text("register-doc"),
            generator="scripts/fpg_registers_doc.py",
            register_count=2,
            registers={"clk_mhz": {"access": "read"}},
        )
    )
    software = catalog.register_control_software(
        ControlSoftwareDraft(
            name=_DESIGN,
            path=str(tmp_path / f"{_DESIGN}.py"),
            sha256=sha256_text("control-script"),
            python_version="2.7",
        )
    )
    profile = catalog.register_config_profile(
        ConfigProfileDraft(
            name=_DESIGN,
            path=str(tmp_path / f"{_DESIGN}.config.yaml"),
            sha256=sha256_text("profile"),
            values={"adc": {"data_mode": "adc"}},
        )
    )
    return firmware.sha256, software.sha256, profile.name


def test_mode_binds_the_triple_and_is_answerable_by_hash(
    catalog: SqlCatalog, facility_id: int, tmp_path: Path
) -> None:
    firmware_sha, script_sha, profile_name = _register_artefacts(catalog, tmp_path)
    backend = catalog.ensure_backend(facility_id=facility_id, name="skarab_01")

    mode = catalog.define_backend_mode(
        BackendModeDraft(
            facility_id=facility_id,
            name=_DESIGN,
            firmware_sha256=firmware_sha,
            register_map_sha256="",  # resolved from the firmware
            control_software_sha256=script_sha,
            profiles=(profile_name,),
        )
    )
    run = catalog.open_run(
        RunDraft(
            name="obs",
            facility_id=facility_id,
            backend_id=backend.id,
            mode_id=mode.id,
            status=RunStatus.RUNNING,
        )
    )

    assert mode.firmware_sha256 == firmware_sha
    assert mode.control_software_sha256 == script_sha
    assert mode.profile_names == (profile_name,)
    assert mode.register_map_sha256  # taken from the firmware, not passed in
    assert run.mode_id == mode.id
    assert run.backend_id == backend.id
    # and the run can answer the question without a join of its own
    assert catalog.get_backend_mode(name=_DESIGN).firmware_sha256 == firmware_sha


def test_firmware_is_content_addressed(catalog: SqlCatalog, tmp_path: Path) -> None:
    """The same hash is the same artefact; a new hash is a new revision."""
    bitstream = tmp_path / f"{_DESIGN}.fpg"
    bitstream.write_bytes(b"one")
    first = catalog.register_firmware(_firmware_draft(bitstream, sha256_file(bitstream)))

    again = catalog.register_firmware(_firmware_draft(bitstream, sha256_file(bitstream)))

    assert again.id == first.id
    assert len(catalog.list_firmware()) == 1

    bitstream.write_bytes(b"two")
    second = catalog.register_firmware(_firmware_draft(bitstream, sha256_file(bitstream)))

    assert second.id != first.id
    assert {image.sha256 for image in catalog.list_firmware()} == {
        first.sha256,
        second.sha256,
    }
    # the name lookup answers with the newest revision of the design
    assert catalog.get_firmware(name=_DESIGN).sha256 == second.sha256


def test_reregistering_a_bitstream_moves_its_path(catalog: SqlCatalog, tmp_path: Path) -> None:
    """The same hash registered from another tree corrects *where* it is.

    The path is not part of the identity, and the field checks the same commit
    out under a different prefix on each machine: a row that keeps the path of
    the tree that first saw the file makes `verify` report the artefact as
    missing everywhere else.
    """
    first = tmp_path / "checkout-a"
    second = tmp_path / "checkout-b"
    first.mkdir()
    second.mkdir()
    bitstream = first / f"{_DESIGN}.fpg"
    bitstream.write_bytes(b"bitstream-bytes")
    digest = sha256_file(bitstream)
    elsewhere = second / f"{_DESIGN}.fpg"
    elsewhere.write_bytes(bitstream.read_bytes())

    original = catalog.register_firmware(_firmware_draft(bitstream, digest))
    moved = catalog.register_firmware(_firmware_draft(elsewhere, digest))

    assert moved.id == original.id  # still one artefact, not a new revision
    assert len(catalog.list_firmware()) == 1
    assert catalog.get_firmware(sha256=digest).path == str(elsewhere)


def test_reregistering_a_script_moves_its_path(catalog: SqlCatalog, tmp_path: Path) -> None:
    """A control script is identified by ``(name, sha256)``, not by its path."""
    first = tmp_path / "checkout-a"
    second = tmp_path / "checkout-b"
    first.mkdir()
    second.mkdir()
    script = first / f"{_DESIGN}.py"
    script.write_text("print('configure')\n", encoding="utf-8")
    digest = sha256_file(script)
    elsewhere = second / f"{_DESIGN}.py"
    elsewhere.write_bytes(script.read_bytes())

    original = catalog.register_control_software(
        ControlSoftwareDraft(name=_DESIGN, path=str(script), sha256=digest, python_version="2.7")
    )
    moved = catalog.register_control_software(
        ControlSoftwareDraft(name=_DESIGN, path=str(elsewhere), sha256=digest)
    )

    assert moved.id == original.id
    assert len(catalog.list_control_software()) == 1
    # re-registering completes what is missing and moves the path, once
    assert moved.python_version == "2.7"
    assert catalog.get_control_software(sha256=digest).path == str(elsewhere)


def test_mode_requires_registered_artefacts(catalog: SqlCatalog, facility_id: int) -> None:
    with pytest.raises(UnknownArtifactError):
        catalog.define_backend_mode(
            BackendModeDraft(
                facility_id=facility_id,
                name="ghost",
                firmware_sha256="0" * 64,
                register_map_sha256="",
                control_software_sha256="1" * 64,
            )
        )


def test_redefining_a_mode_replaces_its_profiles(
    catalog: SqlCatalog, facility_id: int, tmp_path: Path
) -> None:
    firmware_sha, script_sha, profile_name = _register_artefacts(catalog, tmp_path)
    other = catalog.register_config_profile(
        ConfigProfileDraft(
            name="hot_load",
            path=str(tmp_path / "hot.yaml"),
            sha256=sha256_text("hot"),
            values={"adc": {"data_mode": "ramp"}},
        )
    )
    draft = BackendModeDraft(
        facility_id=facility_id,
        name=_DESIGN,
        firmware_sha256=firmware_sha,
        register_map_sha256="",
        control_software_sha256=script_sha,
        profiles=(profile_name,),
    )
    catalog.define_backend_mode(draft)

    redefined = catalog.define_backend_mode(
        BackendModeDraft(
            facility_id=facility_id,
            name=_DESIGN,
            firmware_sha256=firmware_sha,
            register_map_sha256="",
            control_software_sha256=script_sha,
            profiles=(other.name,),
        )
    )

    assert redefined.id is not None
    assert redefined.profile_names == (other.name,)
    assert len(catalog.list_backend_modes(facility_id=facility_id)) == 1


# --------------------------------------------------------------------------- #
# The importer: it reads files, it does not guess
# --------------------------------------------------------------------------- #


def _write_doc(root: Path, *, bitstream: Path | None, digest: str | None = None) -> Path:
    """Write a synthetic register documentation, shaped like the generated one."""
    document = {
        "firmware": {
            "name": _DESIGN,
            "fpg_file": f"{_DESIGN}.fpg",
            "interface_version": None,
            "file": {
                "path": str(bitstream) if bitstream is not None else "/nowhere/design_x.fpg",
                "size_bytes": 15,
                "md5": "d41d8cd98f00b204e9800998ecf8427e",
                "sha256": digest or (sha256_file(bitstream) if bitstream else "0" * 64),
            },
            "register_count": 2,
            "yellow_blocks": {"xps:sw_reg": 2},
            "design": {"hw_sys": "SKARAB:xc7vx690t", "clk_rate": 188},
            "checksums": {"md5_bitstream": "3c2b901669c97d1df0135a2c7fb3eb28"},
            "git": {"mlib_devel": {"commit": "af0acf1841c2f904e31a0de624d85c4580a51a5d"}},
            "generated_at": "2026-09-18 15:18:20",
            "generator": "scripts/fpg_registers_doc.py",
        },
        "registers": {
            "clk_mhz": {"access": "read", "width": 32, "address": 2148778112},
            "decimation": {"access": "write", "width": 32, "address": 2148778120},
        },
        "python_script": {"path": "scripts/x.py", "errors": []},
    }
    path = root / f"{_DESIGN}.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_importer_recomputes_the_bitstream_hash(tmp_path: Path) -> None:
    bitstream = tmp_path / f"{_DESIGN}.fpg"
    bitstream.write_bytes(b"bitstream-bytes")
    doc = _write_doc(tmp_path, bitstream=bitstream)

    loaded = load_firmware_doc(doc)

    assert loaded.bitstream_checked is True
    assert loaded.firmware.sha256 == sha256_file(bitstream)
    assert loaded.firmware.name == _DESIGN
    assert loaded.firmware.hw_sys == "SKARAB:xc7vx690t"
    assert loaded.register_map.register_count == 2
    assert loaded.register_map.sha256 == sha256_file(doc)
    assert loaded.register_map.generated_at is not None
    assert loaded.register_map.generated_at.year == 2026


def test_importer_refuses_a_stale_document(tmp_path: Path) -> None:
    """A document that describes a bitstream which changed is not evidence."""
    bitstream = tmp_path / f"{_DESIGN}.fpg"
    bitstream.write_bytes(b"bitstream-bytes")
    doc = _write_doc(tmp_path, bitstream=bitstream, digest="a" * 64)

    with pytest.raises(FirmwareDocError) as failure:
        load_firmware_doc(doc)

    assert "the bitstream changed" in str(failure.value)


def test_importer_accepts_an_unreachable_bitstream(tmp_path: Path) -> None:
    """Offline import is allowed — but it says so instead of pretending."""
    doc = _write_doc(tmp_path, bitstream=None, digest="b" * 64)

    loaded = load_firmware_doc(doc)

    assert loaded.bitstream_checked is False
    assert loaded.firmware.sha256 == "b" * 64


def test_importer_rejects_a_document_without_a_hash(tmp_path: Path) -> None:
    document = {"firmware": {"name": _DESIGN, "file": {"path": "/tmp/x.fpg"}}}
    path = tmp_path / "broken.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    with pytest.raises(FirmwareDocError):
        load_firmware_doc(path)


def test_config_profile_name_and_values(tmp_path: Path) -> None:
    path = tmp_path / f"{_DESIGN}.config.yaml"
    path.write_text("adc:\n  data_mode: ramp\nskarab:\n  timeout: 1.0\n", encoding="utf-8")

    draft = load_config_profile(path)

    assert draft.name == _DESIGN
    assert draft.values["adc"] == {"data_mode": "ramp"}
    assert draft.sha256 == sha256_file(path)


def test_control_software_contract_is_extracted_from_the_file(tmp_path: Path) -> None:
    path = tmp_path / f"{_DESIGN}.py"
    path.write_text(
        "#!/usr/bin/env python2.7\n"
        "import argparse\n"
        "parser = argparse.ArgumentParser()\n"
        "parser.add_argument('--acquire', action='store_true')\n"
        'parser.add_argument("--stats", action="store_true")\n'
        'parser.add_argument("--stats", action="store_true")\n',
        encoding="utf-8",
    )

    draft = describe_control_software(path)

    assert draft.python_version == "2.7"
    assert draft.contract == {"argv_options": ["--acquire", "--stats"]}
    assert draft.sha256 == sha256_file(path)


def test_importer_and_catalog_round_trip(tmp_path: Path) -> None:
    """The drafts the importer produces are exactly what the catalog registers."""
    bitstream = tmp_path / f"{_DESIGN}.fpg"
    bitstream.write_bytes(b"bitstream-bytes")
    doc = load_firmware_doc(_write_doc(tmp_path, bitstream=bitstream))

    catalog = SqlCatalog(f"sqlite:///{tmp_path / 'catalog.db'}")
    catalog.initialize()
    catalog.register_firmware(doc.firmware)
    register_map = catalog.register_register_map(doc.register_map)
    image = catalog.get_firmware(sha256=doc.firmware.sha256)

    assert image.register_map_id == register_map.id
    assert image.register_map_sha256 == register_map.sha256


def test_real_repository_document_if_present() -> None:
    """Against the artefact committed in the repository (skipped when absent).

    ``pipelines/yaml/`` is tracked, but the ``.fpg`` it documents lives under
    ``repositories/``, which is not: the bitstream check is only exercised where
    the file exists.
    """
    repository = Path(__file__).resolve().parents[3]
    doc_path = repository / "pipelines" / "yaml" / "test_skarab_adc_x2_sysclk.yaml"
    if not doc_path.is_file():
        pytest.skip("the design documentation is not in this checkout")

    loaded = load_firmware_doc(doc_path, verify_bitstream=False)

    assert loaded.firmware.name == "test_skarab_adc_x2_sysclk"
    assert loaded.register_map.register_count == 46
    assert loaded.firmware.yellow_blocks is not None
    assert "xps:sw_reg" in loaded.firmware.yellow_blocks
    assert loaded.firmware.git is not None
