"""src/uirapuru_catalog/tests/test_paths.py

How the catalog writes a file path down and reads it back: relative to the
repository root when the artefact is inside it, so the same commit verifies in
every checkout (bingo-01 and bingo-02 keep the tree at different absolute
paths).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from pathlib import Path

import pytest

from uirapuru_catalog.application.paths import repository_root, resolve_path, store_path

#: The marker the helper walks up to, relative to a fake repository root.
_MARKER = Path("src/uirapuru_catalog/src/uirapuru_catalog")


def _fake_repository(tmp_path: Path) -> Path:
    """A directory that looks like this repository, with one artefact inside."""
    (tmp_path / _MARKER).mkdir(parents=True)
    (tmp_path / "pipelines" / "fpg").mkdir(parents=True)
    (tmp_path / "pipelines" / "fpg" / "design.fpg").write_bytes(b"firmware")
    return tmp_path


def test_repository_root_is_the_tree_that_holds_the_catalog() -> None:
    root = repository_root()

    assert (root / _MARKER).is_dir()
    assert (root / "src" / "uirapuru_catalog" / "tests").is_dir()


def test_a_file_inside_the_repository_is_recorded_relative_to_it(tmp_path: Path) -> None:
    root = _fake_repository(tmp_path)
    bitstream = root / "pipelines" / "fpg" / "design.fpg"

    recorded = store_path(bitstream, root=root)

    assert recorded == "pipelines/fpg/design.fpg"
    assert resolve_path(recorded, root=root) == bitstream


def test_a_file_outside_the_repository_keeps_its_absolute_path(tmp_path: Path) -> None:
    """There is nothing to be relative to: an archive is where it is."""
    root = _fake_repository(tmp_path / "repo")
    outside = tmp_path / "archive" / "design.fpg"
    outside.parent.mkdir()

    recorded = store_path(outside, root=root)

    assert recorded == str(outside)
    assert resolve_path(recorded, root=root) == outside


def test_a_relative_path_is_resolved_from_the_root_not_the_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rule that makes a row mean the same thing in another checkout."""
    root = _fake_repository(tmp_path / "repo")
    monkeypatch.chdir(tmp_path)

    resolved = resolve_path("pipelines/fpg/design.fpg", root=root)

    assert resolved == root / "pipelines" / "fpg" / "design.fpg"
    assert resolved.is_file()
    assert not Path("pipelines/fpg/design.fpg").exists()  # not relative to the cwd


def test_an_empty_path_resolves_to_nothing() -> None:
    assert resolve_path("") == Path("")
