# dkb-ps5-recomp — Unit tests for unified folder/file game dump resolver & GUI upgrades.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for builder/game_source.py and the Obsidian & Gold folder/file GUI."""

from __future__ import annotations

import os
import tarfile
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from builder.game_source import (
    EXEFS_REQUIRED,
    is_supported_game_file,
    locate_extracted_dump,
    resolve_game_source,
)


def _create_fake_dump(root: Path) -> Path:
    exefs = root / "exefs"
    romfs = root / "romfs"
    exefs.mkdir(parents=True, exist_ok=True)
    romfs.mkdir(parents=True, exist_ok=True)
    for name in EXEFS_REQUIRED:
        (exefs / name).write_bytes(b"FAKE")
    return root


def test_supported_extensions() -> None:
    for ext in (".nup", ".nx", ".xci", ".nsp", ".zip", ".7z", ".tar", ".tar.gz", ".tgz", ".tar.xz"):
        assert is_supported_game_file(Path(f"game{ext}"))
    assert not is_supported_game_file(Path("readme.txt"))
    assert not is_supported_game_file(Path("cover.png"))


def test_resolve_unpacked_folder_direct_and_nested(tmp_path: Path) -> None:
    direct = _create_fake_dump(tmp_path / "direct")
    assert resolve_game_source(direct, work_dir=tmp_path / "work") == direct

    outer = tmp_path / "outer"
    nested = _create_fake_dump(outer / "DonkeyKongBananza")
    assert locate_extracted_dump(outer) == nested
    assert resolve_game_source(outer, work_dir=tmp_path / "work") == nested


@pytest.mark.parametrize(("older", "newer"), [("v65536", "v131072"), ("1.9", "1.10")])
def test_resolve_highest_complete_update(tmp_path: Path, older: str, newer: str) -> None:
    _create_fake_dump(tmp_path / "base")
    _create_fake_dump(tmp_path / "updates" / older)
    latest = _create_fake_dump(tmp_path / "updates" / newer)
    (tmp_path / "updates" / "v999999" / "exefs").mkdir(parents=True)

    assert resolve_game_source(tmp_path, work_dir=tmp_path / "work") == latest


def test_wrapped_update_respects_search_depth(tmp_path: Path) -> None:
    wrapper = tmp_path / "Game"
    base = _create_fake_dump(wrapper / "base")
    latest = _create_fake_dump(wrapper / "updates" / "v10")

    assert locate_extracted_dump(tmp_path, max_depth=1) is None
    assert locate_extracted_dump(tmp_path, max_depth=2) == base
    assert locate_extracted_dump(tmp_path, max_depth=3) == latest
    assert locate_extracted_dump(base) == base


def test_shallow_dump_precedes_an_unrelated_nested_layout(tmp_path: Path) -> None:
    _create_fake_dump(tmp_path / "a" / "base")
    _create_fake_dump(tmp_path / "a" / "updates" / "v10")
    shallow = _create_fake_dump(tmp_path / "b")
    assert locate_extracted_dump(tmp_path) == shallow


def test_resolve_wrapped_update_from_zip_and_cache(tmp_path: Path) -> None:
    archive = tmp_path / "game.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for folder in ("base", "updates/v9", "updates/v10"):
            for name in EXEFS_REQUIRED:
                zf.writestr(f"Game/{folder}/exefs/{name}", folder.encode())

    work = tmp_path / "work"
    selected = resolve_game_source(archive, work_dir=work)
    assert (selected / "exefs" / "main").read_bytes() == b"updates/v10"
    logs: list[str] = []
    assert resolve_game_source(archive, work_dir=work, log_cb=logs.append) == selected
    assert any("Reusing already-extracted" in line for line in logs)


def test_resolve_zip_archive_and_reuse_cache(tmp_path: Path) -> None:
    src = _create_fake_dump(tmp_path / "src_dump")
    zip_path = tmp_path / "dkb_dump.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for p in src.rglob("*"):
            if p.is_file():
                zf.write(p, arcname=str(Path("DKB") / p.relative_to(src)))

    logs: list[str] = []
    work = tmp_path / "work"
    resolved = resolve_game_source(zip_path, work_dir=work, log_cb=logs.append)
    assert (resolved / "exefs" / "main").is_file()

    # Second call should reuse cached extraction via stamp
    logs2: list[str] = []
    resolved2 = resolve_game_source(zip_path, work_dir=work, log_cb=logs2.append)
    assert resolved2 == resolved
    assert any("Reusing already-extracted" in line for line in logs2)


def test_resolve_zip_rejects_path_traversal(tmp_path: Path) -> None:
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.txt", "nope")

    with pytest.raises(ValueError, match="Unsafe zip member path"):
        resolve_game_source(bad_zip, work_dir=tmp_path / "work")


def test_resolve_tar_gz_archive(tmp_path: Path) -> None:
    src = _create_fake_dump(tmp_path / "tar_src")
    tar_path = tmp_path / "dkb_dump.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(src, arcname="DKB")

    resolved = resolve_game_source(tar_path, work_dir=tmp_path / "work")
    assert (resolved / "exefs" / "main.npdm").is_file()


def test_resolve_nup_delegates_to_extract_nup(tmp_path: Path) -> None:
    fake_upstream = tmp_path / "upstream"
    (fake_upstream / "tools").mkdir(parents=True)
    (fake_upstream / "tools" / "extract_nup.py").write_text("# stub\n", encoding="utf-8")

    nup_file = tmp_path / "game.nup"
    nup_file.write_bytes(b"NUP0")
    work = tmp_path / "work"

    def _fake_run(cmd: list[str], check: bool = True) -> None:
        out_idx = cmd.index("--out") + 1
        _create_fake_dump(Path(cmd[out_idx]))

    with mock.patch("builder.game_source.subprocess.run", side_effect=_fake_run) as m_run:
        resolved = resolve_game_source(nup_file, work_dir=work, upstream_root=fake_upstream)
    assert (resolved / "exefs" / "main").is_file()
    assert "extract_nup.py" in m_run.call_args[0][0][1]


@pytest.mark.parametrize("member", ["Game.nup", "folder/Other.nup"])
def test_wrapped_container_reuses_archive_cache(tmp_path: Path, member: str) -> None:
    archive = tmp_path / "Game.zip"
    work = tmp_path / "work"
    upstream = tmp_path / "upstream"
    tools = upstream / "tools"
    tools.mkdir(parents=True)
    (tools / "extract_nup.py").touch()

    def fake_extract(cmd: list[str], check: bool) -> None:
        contents = Path(cmd[2]).read_bytes()
        dump = _create_fake_dump(Path(cmd[cmd.index("--out") + 1]) / "base")
        (dump / "exefs" / "main").write_bytes(contents)

    with mock.patch("builder.game_source.subprocess.run", side_effect=fake_extract) as extract:
        for count, contents in enumerate((b"first", b"replacement"), start=1):
            with zipfile.ZipFile(archive, "w") as wrapped:
                wrapped.writestr(member, contents)
            resolved = resolve_game_source(archive, work_dir=work, upstream_root=upstream)
            assert (resolved / "exefs" / "main").read_bytes() == contents
            with mock.patch("builder.game_source._safe_extract_zip", side_effect=AssertionError("cache miss")):
                assert resolve_game_source(archive, work_dir=work, upstream_root=upstream) == resolved
            assert extract.call_count == count

        other_archive = tmp_path / "Second.zip"
        with zipfile.ZipFile(other_archive, "w") as wrapped:
            wrapped.writestr(member, b"independent")
        other = resolve_game_source(other_archive, work_dir=work, upstream_root=upstream)
        assert (other / "exefs" / "main").read_bytes() == b"independent"
        assert (resolved / "exefs" / "main").read_bytes() == b"replacement"


def test_resolve_xci_requires_keys_and_delegates(tmp_path: Path) -> None:
    fake_upstream = tmp_path / "upstream"
    (fake_upstream / "tools").mkdir(parents=True)
    (fake_upstream / "tools" / "extract.py").write_text("# stub\n", encoding="utf-8")

    xci_file = tmp_path / "game.xci"
    xci_file.write_bytes(b"XCI0")
    keys_file = tmp_path / "prod.keys"
    keys_file.write_text("# user keys\n", encoding="utf-8")

    with mock.patch("builder.game_source._default_keys_path", return_value=None):
        with pytest.raises(RuntimeError, match="prod.keys"):
            resolve_game_source(xci_file, work_dir=tmp_path / "work", upstream_root=fake_upstream)

    def _fake_run(cmd: list[str], check: bool = True) -> None:
        out_idx = cmd.index("--work") + 1
        _create_fake_dump(Path(cmd[out_idx]) / "extracted" / "v320")

    with mock.patch("builder.game_source.subprocess.run", side_effect=_fake_run) as m_run:
        resolved = resolve_game_source(
            xci_file,
            work_dir=tmp_path / "work",
            upstream_root=fake_upstream,
            keys_path=keys_file,
        )
    assert (resolved / "exefs" / "sdk").is_file()
    assert "--keys" in m_run.call_args[0][0]


def test_gui_retro_anime_hud_and_folder_file_controls(monkeypatch: pytest.MonkeyPatch) -> None:
    pyqt6 = pytest.importorskip("PyQt6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    import builder.gui as gui_mod

    app = pyqt6.QApplication.instance() or pyqt6.QApplication([])
    win = gui_mod.PS5OrbitalsBuilderWindow(lang="en", auto_connect_modal=False)
    assert not win.windowIcon().isNull()
    assert all(win.stack.widget(i).widget().objectName() == "BuilderPage" for i in range(win.stack.count()))
    assert len(win.nav_buttons) == 3
    assert win.btn_browse_gdir.text() == "Folder"
    assert win.btn_browse_game.text() == "Choose file"
    assert not win.out_edit.text().startswith("/tmp/.mount_")

    win.set_language("es")
    assert win.btn_browse_gdir.text() == "Carpeta"
    assert win.btn_browse_game.text() == "Elegir archivo"
    win.close()
    app.processEvents()


@pytest.mark.parametrize("suffix", [".nsp", ".XCI"])
def test_stock_builder_explains_raw_containers_even_with_keys(tmp_path, suffix):
    game = tmp_path / ("Orbitals" + suffix)
    game.touch()
    keys = tmp_path / "prod.keys"
    keys.touch()
    with pytest.raises(RuntimeError, match=r"separate extractor.*\.nup.*exefs/ and romfs/"):
        resolve_game_source(game, work_dir=tmp_path / "work", upstream_root=tmp_path, keys_path=keys)
