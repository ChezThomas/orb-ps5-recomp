# SPDX-License-Identifier: GPL-3.0-or-later
import zipfile

import pytest

from builder import cli
from builder.ftp_deploy import deploy_full_title
from builder.game_source import EXEFS_REQUIRED


@pytest.fixture
def title(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBITALS_APPIMAGE_ROOT", str(tmp_path))
    directory = tmp_path / "out" / cli.TITLE_ID
    for name in ("eboot.bin", "sce_module/libc.prx", "sce_sys/param.json"):
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    return directory


@pytest.mark.parametrize("kind", ["archive", "wrapped-folder", "partial", "none"])
def test_deploy_inputs(tmp_path, title, monkeypatch, kind):
    dump = tmp_path / "game"
    files = [f"exefs/{name}" for name in EXEFS_REQUIRED] + ["romfs/chapter.bin"]
    game_input = None
    if kind == "archive":
        game_input = tmp_path / "game.zip"
        with zipfile.ZipFile(game_input, "w") as archive:
            for name in files:
                archive.writestr(f"Game/{name}", name)
    elif kind == "wrapped-folder":
        game_input = dump
        for name in files:
            path = dump / "Game" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
    elif kind == "partial":
        game_input = dump
        dump.mkdir()
        (dump / "ent_table.bin").touch()
        files = ["ent_table.bin"]
    else:
        files = []

    planned = []

    def dry_run(*args, **kwargs):
        result = deploy_full_title(*args, **kwargs)
        planned.extend(result.uploaded)
        return result

    monkeypatch.setattr(cli, "deploy_full_title", dry_run)
    args = ["--deploy-ftp", "localhost", "--dry-run", "--title-dir", str(title)]
    if game_input:
        args += ["--game-dir", str(game_input)]
    assert cli.main(args) == 0
    data = "/data/orbitals-ps5/Orbitals_data/"
    assert {remote.removeprefix(data) for remote in planned if remote.startswith(data)} == set(files)
    assert planned[-1].endswith("/sce_sys/param.json")


def test_build_and_deploy_use_the_dump_returned_by_the_build(tmp_path, title, monkeypatch):
    source = tmp_path / "game.zip"
    source.touch()
    dump = tmp_path / "resolved"
    (dump / "romfs").mkdir(parents=True)
    (dump / "romfs" / "chapter.bin").touch()
    monkeypatch.setenv("ORBITALS_GAME_DIR", str(source))

    def build(**kwargs):
        assert kwargs["game_dir"] == source
        return dump

    def dry_run(*args, **kwargs):
        result = deploy_full_title(*args, **kwargs)
        assert "/data/orbitals-ps5/Orbitals_data/romfs/chapter.bin" in result.uploaded
        return result

    monkeypatch.setattr(cli, "run_full_build", build)
    monkeypatch.setattr(cli, "deploy_full_title", dry_run)
    assert cli.main(["--build", "--deploy-ftp", "localhost", "--dry-run", "--title-dir", str(title)]) == 0


def test_deploy_rejects_empty_executable_in_partial_input(tmp_path, title):
    game = tmp_path / "game"
    (game / "exefs").mkdir(parents=True)
    (game / "exefs/main").touch()
    args = ["--deploy-ftp", "localhost", "--dry-run", "--title-dir", str(title), "--game-dir", str(game)]
    with pytest.raises(ValueError, match="No valid exefs"):
        cli.main(args)
    (game / "exefs/main").write_bytes(b"partial executable")
    assert cli.main(args) == 0
