#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Create a Finder launcher for the Builder in this source checkout."""

import importlib.util
import os
import plistlib
import shlex
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
from builder import __version__


def write_app_icon(master: Path, resources: Path) -> Path:
    from PIL import Image

    resources.mkdir(parents=True, exist_ok=True)
    icon = resources / "Builder.icns"
    with Image.open(master) as image:
        image.save(icon, format="ICNS")
    return icon


def create_launcher(checkout: Path, python: Path, app: Path) -> None:
    contents = app / "Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    info = {
        "CFBundleExecutable": "launch",
        "CFBundleIdentifier": "io.github.cloudiny.orb-ps5-recomp.builder",
        "CFBundleName": "PS5 Orbitals Builder",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
    }
    master = checkout / "builder/assets/builder-icon.png"
    if master.is_file() and importlib.util.find_spec("PIL") is not None:
        info["CFBundleIconFile"] = write_app_icon(master, contents / "Resources").name
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(info, stream)

    launcher = macos / "launch"
    checkout = checkout.resolve()
    checkout_path = os.path.relpath(checkout, macos.resolve())
    # Resolve the directory only. Following the python symlink would bypass the venv.
    python_path = os.path.relpath(python.parent.resolve() / python.name, checkout)
    launcher.write_text(f"""#!/bin/sh
unset CDPATH
checkout={shlex.quote(checkout_path)}
interpreter={shlex.quote(python_path)}
if cd -P "$(dirname "$0")" && cd -P "./$checkout" &&
    [ -f builder/gui.py ] && [ -f scripts/launch_macos_gui.py ] && [ -x "$interpreter" ]; then
    python="$PWD/$interpreter"
    export PATH="$(dirname "$python"):/opt/homebrew/bin:/usr/local/bin:$PATH"
    exec "$python" scripts/launch_macos_gui.py "$@"
fi
/usr/bin/osascript -e 'display alert "Builder checkout or Python environment missing" message "Keep the app in its generated location or run scripts/make_macos_launcher.py again."'
exit 1
""", encoding="utf-8")
    launcher.chmod(0o755)


if __name__ == "__main__":
    if sys.platform != "darwin":
        raise SystemExit("Run this script on macOS.")
    try:
        from PyQt6 import QtWidgets
        from PIL import Image
    except ImportError as error:
        raise SystemExit(f"Install PyQt6 and Pillow in this Python environment: {error}")
    app = PROJECT_ROOT / "out" / "PS5 Orbitals Builder.app"
    create_launcher(PROJECT_ROOT, Path(sys.executable), app)
    print(app)
