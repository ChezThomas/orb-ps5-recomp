# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from scripts import launch_macos_gui
from scripts.make_macos_launcher import create_launcher


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS application bundle")
@pytest.mark.parametrize("safe_path", [False, True])
def test_launcher_runs_checkout_with_selected_python(tmp_path: Path, monkeypatch, safe_path: bool) -> None:
    monkeypatch.delenv("PYTHONPATH", raising=False)
    if safe_path:
        monkeypatch.setenv("PYTHONSAFEPATH", "1")
    else:
        monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    checkout = tmp_path / "Developer's $Projects" / "orb"
    (checkout / "scripts").mkdir(parents=True)
    shutil.copyfile(launch_macos_gui.__file__, checkout / "scripts" / "launch_macos_gui.py")
    package = checkout / "builder"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "gui.py").write_text(
        "import json, os, sys\n"
        "def main(argv):\n"
        "    print(json.dumps([os.getcwd(), sys.prefix, sys.executable, argv]))\n"
        "    return 0\n",
        encoding="utf-8",
    )
    python = checkout / ".venv" / "bin" / "python"
    venv.EnvBuilder(symlinks=True).create(python.parent.parent)
    app = tmp_path / "Applications" / "PS5 Orbitals Builder.app"
    create_launcher(checkout, python, app)
    contents = app / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    executable = contents / "MacOS" / info["CFBundleExecutable"]
    assert str(tmp_path.resolve()) not in executable.read_text(encoding="utf-8")
    result = subprocess.check_output([executable, "--lang", "es"], cwd=tmp_path)
    cwd, prefix, interpreter, args = json.loads(result)
    assert Path(cwd).samefile(checkout)
    assert Path(prefix).samefile(python.parent.parent)
    assert interpreter == str(python)
    assert args == ["--lang", "es"]


def test_checkout_launcher_uses_project_icon(tmp_path):
    image = pytest.importorskip("PIL.Image")
    checkout = Path(__file__).resolve().parents[1]
    app = tmp_path / "PS5 Orbitals Builder.app"
    create_launcher(checkout, Path(sys.executable), app)
    contents = app / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    with image.open(contents / "Resources" / info["CFBundleIconFile"]) as icon:
        assert icon.size == (1024, 1024) and (16, 16, 2) in icon.info["sizes"]


@pytest.mark.parametrize("tty_stream", [None, "stdin", "stdout", "stderr"])
def test_startup_error_explains_missing_qt(monkeypatch, capsys, tty_stream: str | None) -> None:
    from unittest.mock import Mock

    monkeypatch.setitem(sys.modules, "PyQt6.QtWidgets", None)
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(getattr(sys, name), "isatty", lambda name=name: name == tty_stream)
    alert = Mock()
    monkeypatch.setattr(launch_macos_gui.subprocess, "run", alert)

    assert launch_macos_gui.launch([]) == 1
    message = capsys.readouterr().err.strip()
    assert "PyQt6.QtWidgets" in message and "README.md" in message
    if tty_stream is not None:
        alert.assert_not_called()
    else:
        alert.assert_called_once()
        args = alert.call_args.args[0]
        assert args[0] == "/usr/bin/osascript" and args[-1] == message
