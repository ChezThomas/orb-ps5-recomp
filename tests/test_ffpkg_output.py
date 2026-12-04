# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess
import sys
from pathlib import Path

import pytest

from builder.ffpkg import build_ffpkg


@pytest.fixture
def package_build(tmp_path):
    game = tmp_path / "game"
    (game / "exefs").mkdir(parents=True)
    (game / "romfs").mkdir()
    dll = tmp_path / "UFS2Tool.dll"
    dll.touch()
    output = tmp_path / "out" / "title.ffpkg"
    output.parent.mkdir()
    output.write_bytes(b"previous")

    def build(label):
        title = tmp_path / label
        (title / "sce_module").mkdir(parents=True)
        (title / "sce_sys").mkdir()
        (title / "eboot.bin").write_bytes(label.encode())
        (title / "sce_module" / "libc.prx").touch()
        (title / "sce_sys" / "param.json").write_text("{}")
        return build_ffpkg(title, game_dir=game, out_ffpkg=output, ufs2tool_dll=dll, dotnet=sys.executable)

    return build, output


def test_overlapping_builds_publish_their_own_packages(package_build, monkeypatch):
    build, output = package_build

    def run(cmd, **kwargs):
        image = Path(cmd[-1])
        if cmd[2] == "newfs":
            stage = Path(cmd[cmd.index("-D") + 1])
            contents = (stage / "eboot.bin").read_bytes()
            image.write_bytes(contents)
            if contents == b"first":
                assert output.read_bytes() == b"previous"
                assert build("second").read_bytes() == b"second"
                assert (stage / "eboot.bin").read_bytes() == b"first"
        else:
            assert cmd[2] == "fsck_ufs"
            assert image.is_file()
        return subprocess.CompletedProcess(cmd, 0, stdout="is clean", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    assert build("first").read_bytes() == b"first"
    assert list(output.parent.iterdir()) == [output]


@pytest.mark.parametrize(("failure", "error"), [("newfs", subprocess.CalledProcessError), ("fsck_ufs", RuntimeError)])
def test_failed_build_preserves_previous_package_and_removes_partial_image(package_build, monkeypatch, failure, error):
    build, output = package_build

    def fail(cmd, **kwargs):
        if cmd[2] == "newfs":
            Path(cmd[-1]).write_bytes(b"partial image")
            if failure == "newfs":
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0)
        assert cmd[2] == "fsck_ufs"
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="invalid image")

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(error):
        build("replacement")
    assert output.read_bytes() == b"previous"
    assert list(output.parent.iterdir()) == [output]
