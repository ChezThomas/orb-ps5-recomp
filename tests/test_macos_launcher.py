# SPDX-License-Identifier: GPL-3.0-or-later
import json
import plistlib
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from scripts.make_macos_launcher import create_launcher


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS application bundle")
def test_launcher_runs_checkout_with_selected_python(tmp_path: Path) -> None:
    checkout = tmp_path / "Developer's Projects" / "orb"
    package = checkout / "builder"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "gui.py").write_text(
        "import json, os, sys\n"
        "print(json.dumps([os.getcwd(), sys.prefix, sys.executable, sys.argv[1:]]))\n",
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
