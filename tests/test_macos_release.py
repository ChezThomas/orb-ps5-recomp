# SPDX-License-Identifier: GPL-3.0-or-later
"""Set ORBITALS_TEST_MACOS_ZIP to exercise a built release on macOS."""

import hashlib
import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.macos import launch


@pytest.mark.parametrize("args", [["--cli", "--check"], ["--lang", "es"]])
def test_installed_modes_isolate_child_environment(tmp_path, monkeypatch, args):
    from builder import cli
    from scripts import launch_macos_gui

    received = []
    monkeypatch.setattr(launch, "cocoa_plugin_error", lambda _path: None)
    monkeypatch.setattr(cli, "main", lambda argv: received.append(argv) or 0)
    monkeypatch.setattr(launch_macos_gui, "launch", lambda argv: received.append(argv) or 0)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(os, "environ", dict(os.environ, PYTHONHOME="/wrong", PYTHONPATH="/wrong"))
    monkeypatch.chdir(tmp_path)
    assert launch.main(args) == 0
    data = tmp_path / "Library/Application Support/PS5 Orbitals Builder"
    assert Path(os.environ["ORBITALS_DESKTOP_OUTPUT"]) == data and data.is_dir()
    assert Path(os.environ["PYTHONPATH"]) == Path(launch.__file__).resolve().parents[2]
    assert "PYTHONHOME" not in os.environ and os.environ["PYTHONDONTWRITEBYTECODE"] == "1"
    assert Path(os.environ["PATH"].split(os.pathsep)[0]) == Path(sys.executable).parent
    assert Path(os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"]).parts[-4:] == ("PyQt6", "Qt6", "plugins", "platforms")
    if args[0] == "--cli":
        assert received == [args[1:]] and Path.cwd() == tmp_path
    else:
        assert received == [args] and Path.cwd() == data


@pytest.mark.parametrize("mode,expected", [(["--cli", "--check"], "cli"), ([], "alert"),
                                            (["--lang", "en"], "gui")])
def test_platform_preflight_only_blocks_native_gui(tmp_path, monkeypatch, mode, expected):
    from builder import cli
    from scripts import launch_macos_gui

    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(os, "environ", dict(os.environ, QT_QPA_PLATFORM="minimal" if expected == "gui" else "cocoa"))
    monkeypatch.chdir(tmp_path)
    observed = []
    monkeypatch.setattr(launch, "cocoa_plugin_error", lambda _path: "Missing plugin")
    monkeypatch.setattr(launch, "report_startup_error", lambda _message: observed.append("alert") or 1)
    monkeypatch.setattr(cli, "main", lambda _args: observed.append("cli") or 0)
    monkeypatch.setattr(launch_macos_gui, "launch", lambda _args: observed.append("gui") or 0)
    assert launch.main(mode) == int(expected == "alert")
    assert observed == [expected]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Finder hidden flag")
@pytest.mark.parametrize("state", ["missing", "hidden", "invalid"])
def test_cocoa_preflight_rejects_bad_plugin_without_starting_gui(tmp_path, state):
    pytest.importorskip("PyQt6.QtCore")
    plugin = tmp_path / "libqcocoa.dylib"
    if state != "missing":
        plugin.write_bytes(b"not a plugin")
    if state == "hidden":
        import stat
        os.chflags(plugin, stat.UF_HIDDEN)
    message = launch.cocoa_plugin_error(tmp_path)
    assert ("could not be loaded" if state == "invalid" else "missing or hidden") in message


@pytest.mark.skipif(sys.platform != "darwin" or not os.environ.get("ORBITALS_TEST_MACOS_ZIP"),
                    reason="requires a built macOS ZIP")
def test_relocated_release_loads_its_own_runtime_and_platform_plugin(tmp_path):
    archive = Path(os.environ["ORBITALS_TEST_MACOS_ZIP"]).resolve()
    checksum = Path(str(archive) + ".sha256").read_text().split()[0]
    with archive.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == checksum
    destination = tmp_path / "Relocated apps"
    subprocess.run(["/usr/bin/ditto", "-x", "-k", archive, destination], check=True)
    app = destination / "PS5 Orbitals Builder.app"
    contents = app / "Contents"
    plist = plistlib.loads((contents / "Info.plist").read_bytes())
    assert plist["LSMinimumSystemVersion"] == "14.4"
    entry = contents / "MacOS" / plist["CFBundleExecutable"]
    resources = contents / "Resources"
    from PIL import Image, ImageChops
    with Image.open(resources / plist["CFBundleIconFile"]) as icon:
        sizes = {width * scale for width, _height, scale in icon.info["sizes"]}
        assert {32, 64, 128, 256, 512, 1024} <= sizes
        assert (16, 16, 2) in icon.info["sizes"]
        with Image.open(resources / "project/builder/assets/builder-icon.png") as source:
            assert icon.size == source.size == (1024, 1024)
            assert not any(band.getbbox() for band in ImageChops.difference(
                icon.convert("RGBA"), source.convert("RGBA")).split())
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONPATH": "/wrong", "PYTHONHOME": "/wrong"}
    check = subprocess.check_output([entry, "--cli", "--check", "--json"], cwd=tmp_path, env=env)
    status = json.loads(check)
    assert status["caps"]["ok"] and status["upstream"]["ok"] and status["pyqt6"]["ok"]
    assert Path(status["upstream"]["path"]).is_relative_to(resources)
    assert Path(status["eboot"]["path"]).is_relative_to(tmp_path / "Library/Application Support")
    subprocess.run([entry, "--cli", "--artwork-only", "--title-dir", "sample title"],
                   cwd=tmp_path, env=env, check=True)
    icon = tmp_path / "sample title/sce_sys/icon0.png"
    assert icon.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    # Qt skips files with the Finder hidden flag during plugin discovery, even if dlopen succeeds.
    probe = '''
from pathlib import Path
from PyQt6.QtCore import QDir, QLibraryInfo, QPluginLoader
from PyQt6.QtWidgets import QMainWindow
from PIL import Image
plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms"
assert "libqcocoa.dylib" in QDir(str(plugins)).entryList(QDir.Filter.Files)
loader = QPluginLoader(str(plugins / "libqcocoa.dylib"))
assert loader.load(), loader.errorString()
assert Image.new("RGB", (1, 1)).size == (1, 1)
'''
    subprocess.run([resources / "python/bin/python3", "-I", "-B", "-c", probe], env=env, check=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
