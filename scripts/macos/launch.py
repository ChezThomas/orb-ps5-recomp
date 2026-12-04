# SPDX-License-Identifier: GPL-3.0-or-later
"""Start the installed macOS app with a writable data directory and bundled Python."""

import os
import subprocess
import sys
import sysconfig
from pathlib import Path


def cocoa_plugin_error(platforms: Path) -> str | None:
    from PyQt6.QtCore import QDir, QPluginLoader

    name = "libqcocoa.dylib"
    if name not in QDir(str(platforms)).entryList(QDir.Filter.Files):
        return f"The bundled Cocoa platform plugin ({name}) is missing or hidden."
    loader = QPluginLoader(str(platforms / name))
    if not loader.load():
        return f"The bundled Cocoa platform plugin could not be loaded.\n{loader.errorString()}"
    return None


def report_startup_error(error: str) -> int:
    message = f"{error}\n\nExtract the complete macOS Builder ZIP again and open the new app."
    print(message, file=sys.stderr)
    if not any(stream and stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
        subprocess.run(["/usr/bin/osascript", "-e",
                        'on run argv\ndisplay alert "Could not start PS5 Orbitals Builder" '
                        'message (item 1 of argv)\nend run', message], check=False)
    return 1


def main(argv: list[str]) -> int:
    project = Path(__file__).resolve().parents[2]
    output = Path.home() / "Library" / "Application Support" / "PS5 Orbitals Builder"
    output.mkdir(parents=True, exist_ok=True)
    os.environ["ORBITALS_DESKTOP_OUTPUT"] = str(output)
    # Child processes also need the packaged modules and must leave the app read-only.
    os.environ.pop("PYTHONHOME", None)
    os.environ["PYTHONPATH"] = str(project)
    os.environ["PYTHONNOUSERSITE"] = "1"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["PATH"] = os.pathsep.join((str(Path(sys.executable).parent), "/opt/homebrew/bin",
                                          "/usr/local/bin", os.environ.get("PATH", os.defpath)))
    plugins = Path(sysconfig.get_path("platlib")) / "PyQt6/Qt6/plugins"
    os.environ["QT_PLUGIN_PATH"] = str(plugins)
    os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins / "platforms")
    sys.path.insert(0, str(project))
    if argv[:1] == ["--cli"]:
        from builder.cli import main as cli
        return cli(argv[1:])
    if os.environ.get("QT_QPA_PLATFORM", "cocoa").split(":", 1)[0] == "cocoa":
        try:
            error = cocoa_plugin_error(plugins / "platforms")
        except ImportError as exc:
            error = str(exc)
        if error:
            return report_startup_error(error)
    os.chdir(output)
    from scripts.launch_macos_gui import launch
    return launch(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
