# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import tarfile
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from builder.game_source import EXEFS_REQUIRED, locate_extracted_dump, resolve_game_source


def write_archive(archive: Path) -> None:
    with zipfile.ZipFile(archive, "w") as zf:
        for directory in ("updates/v1", "updates/v2"):
            for name in EXEFS_REQUIRED:
                zf.writestr(f"{directory}/exefs/{name}", f"{directory}/{name}")
        zf.writestr("updates/v2/romfs/chapter/first", b"first")
        zf.writestr("updates/v2/romfs/chapter/second", b"second")
        zf.writestr("updates/v2/romfs/empty", b"")
        zf.writestr("updates/v2/romfs.bin", b"image")


@pytest.mark.parametrize(("relative", "replacement"), [
    ("exefs/main", b""), ("exefs/sdk", b"s"), ("romfs/chapter/second", None),
    ("romfs/chapter/first", b"s"), ("romfs/empty", None), ("romfs.bin", None),
])
def test_cache_repairs_damaged_extraction(tmp_path: Path, relative: str, replacement: bytes | None) -> None:
    archive, work = tmp_path / "source.zip", tmp_path / "cache"
    write_archive(archive)
    selected = resolve_game_source(archive, work_dir=work)
    assert selected.name == "v2"
    path = selected / relative
    original = path.read_bytes()
    if replacement is None:
        path.unlink()
    else:
        path.write_bytes(replacement)
    assert resolve_game_source(archive, work_dir=work) == selected
    assert path.read_bytes() == original
    (selected / "romfs/generated").write_bytes(b"added locally")
    with patch("builder.game_source._safe_extract_zip", side_effect=AssertionError("unexpected rebuild")):
        assert resolve_game_source(archive, work_dir=work) == selected


def test_rebuild_legacy_stamp_with_missing_asset(tmp_path: Path) -> None:
    archive, work = tmp_path / "source.zip", tmp_path / "cache"
    write_archive(archive)
    dump = resolve_game_source(archive, work_dir=work)
    stamp = work / "extracted-source/.orbitals_extract_stamp.json"
    stat = archive.stat()
    stamp.write_text(json.dumps({"source": str(archive), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}))
    asset = dump / "romfs/chapter/second"
    asset.unlink()
    assert resolve_game_source(archive, work_dir=work) == dump
    assert asset.read_bytes() == b"second"


@pytest.mark.parametrize("name", EXEFS_REQUIRED)
def test_empty_required_file_disqualifies_update_and_direct_dump(tmp_path: Path, name: str) -> None:
    for version in ("v1", "v2"):
        exefs = tmp_path / "updates" / version / "exefs"
        exefs.mkdir(parents=True)
        for required in EXEFS_REQUIRED:
            (exefs / required).write_bytes(b"ok")
    bad = tmp_path / "updates/v2"
    (bad / "romfs").mkdir()
    (bad / "exefs" / name).write_bytes(b"")
    assert locate_extracted_dump(tmp_path) == tmp_path / "updates/v1"
    with pytest.raises(ValueError, match="No valid exefs"):
        resolve_game_source(bad, work_dir=tmp_path / "cache")


def test_romfs_only_input_remains_usable(tmp_path: Path) -> None:
    (tmp_path / "romfs").mkdir()
    assert resolve_game_source(tmp_path, work_dir=tmp_path / "cache") == tmp_path


def archive_with_links(tmp_path: Path) -> Path:
    source = tmp_path / "layout"
    data = source / "data"
    exefs = data / "exefs"
    exefs.mkdir(parents=True)
    (data / "main.bin").write_bytes(b"executable")
    try:
        (source / "exefs").symlink_to("data/exefs", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    for name in EXEFS_REQUIRED:
        if name == "main":
            (exefs / name).symlink_to("../main.bin")
        else:
            (exefs / name).write_bytes(b"entry")
    romfs = source / "romfs"
    (romfs / "assets").mkdir(parents=True)
    (romfs / "assets/chapter").write_bytes(b"chapter")
    (romfs / "future").symlink_to("future.asset")
    (romfs / "cycle").symlink_to(".", target_is_directory=True)
    (romfs / "alias").symlink_to("assets", target_is_directory=True)
    archive = tmp_path / "game.tar"
    with tarfile.open(archive, "w", dereference=False) as tf:
        tf.add(source, arcname="Game")
    return archive


@pytest.mark.parametrize("damage", ["delete", "retarget", "regular", "linked executable", "linked asset"])
def test_cache_preserves_tar_links_and_repairs_damage(tmp_path: Path, damage: str) -> None:
    archive, work = archive_with_links(tmp_path), tmp_path / "cache"
    dump = resolve_game_source(archive, work_dir=work)
    dangling = dump / "romfs/future"
    assert os.readlink(dangling) == "future.asset"
    assert (dump / "romfs/alias/chapter").read_bytes() == b"chapter"
    assert (dump / "exefs/main").read_bytes() == b"executable"
    with patch("builder.game_source._safe_extract_tar", side_effect=AssertionError("unexpected rebuild")):
        assert resolve_game_source(archive, work_dir=work) == dump
    if damage == "linked executable":
        (dump / "data/main.bin").write_bytes(b"truncated")
    elif damage == "linked asset":
        (dump / "romfs/assets/chapter").unlink()
    else:
        dangling.unlink()
        if damage == "retarget":
            dangling.symlink_to("other.asset")
        elif damage == "regular":
            dangling.touch()
    assert resolve_game_source(archive, work_dir=work) == dump
    assert os.readlink(dangling) == "future.asset"
    assert os.readlink(dump / "romfs/cycle") == "."
    assert (dump / "exefs/main").read_bytes() == b"executable"
    assert (dump / "romfs/alias/chapter").read_bytes() == b"chapter"


def test_retargeted_directory_link_leaves_external_directory_alone(tmp_path: Path) -> None:
    archive, work = archive_with_links(tmp_path), tmp_path / "cache"
    dump = resolve_game_source(archive, work_dir=work)
    alias = dump / "romfs/alias"
    alias.unlink()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "checkpoint").write_bytes(b"keep")
    alias.symlink_to(outside, target_is_directory=True)
    iterdir = Path.iterdir

    def inside_only(path: Path):
        assert path.resolve() != outside
        return iterdir(path)

    with patch.object(Path, "iterdir", inside_only):
        assert resolve_game_source(archive, work_dir=work) == dump
    assert os.readlink(alias) == "assets"
    assert (outside / "checkpoint").read_bytes() == b"keep"


def test_cache_directory_link_is_rejected_before_inventory(tmp_path: Path) -> None:
    archive, work = archive_with_links(tmp_path), tmp_path / "cache"
    work.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (work / "extracted-game").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="cache directory is a symbolic link"):
        resolve_game_source(archive, work_dir=work)
    assert list(outside.iterdir()) == []


def test_extractor_output_with_external_required_binary_is_rejected(tmp_path: Path) -> None:
    archive, work = archive_with_links(tmp_path), tmp_path / "cache"
    outside = tmp_path / "external-main"
    outside.write_bytes(b"external executable")

    def extract(_archive: Path, root: Path) -> None:
        exefs = root / "exefs"
        exefs.mkdir(parents=True)
        for name in EXEFS_REQUIRED:
            if name == "main":
                (exefs / name).symlink_to(outside)
            else:
                (exefs / name).write_bytes(b"entry")

    with patch("builder.game_source._safe_extract_tar", side_effect=extract):
        with pytest.raises(ValueError, match="ExeFS points outside"):
            resolve_game_source(archive, work_dir=work)
    assert not (work / "extracted-game/.orbitals_extract_stamp.json").exists()
