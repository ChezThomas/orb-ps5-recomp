#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package the Apple Silicon Builder with its own relocatable Python and Qt runtime."""

import argparse
import hashlib
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from make_appimage import PROJECT_ROOT, stage_appdir
from builder import __version__
from scripts.make_macos_launcher import write_app_icon

RUNTIME_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261201/"
    "cpython-3.13.18%2B20261201-aarch64-apple-darwin-pgo%2Blto-full.tar.zst"
)
RUNTIME_SHA256 = "f0c9f1fd14eb4d934d5c7630a9003eabdcc6002ccaa82347709725ac0d7d10ed"
APP_NAME = "PS5 Orbitals Builder"
MAC_SOURCES = PROJECT_ROOT / "scripts" / "macos"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install_python(resources: Path, scratch: Path, archive: Path | None, wheels: Path | None) -> Path:
    if archive is None:
        archive = scratch / "python.tar.zst"
        with urllib.request.urlopen(RUNTIME_URL, timeout=120) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
    if digest(archive) != RUNTIME_SHA256:
        raise ValueError("The macOS Python runtime does not match the pinned SHA-256")
    # The full release includes notices for the libraries statically linked into Python.
    subprocess.run(["/usr/bin/tar", "-xf", str(archive), "-C", str(scratch),
                    "python/install", "python/licenses"], check=True)
    home = resources / "python"
    (scratch / "python/install").rename(home)
    (scratch / "python/licenses").rename(home / "licenses")
    python = home / "bin/python3"
    wheel_source = ["--no-index", "--find-links", str(wheels)] if wheels else []
    # --target keeps pip's receipt paths relative and allows dropping unused console scripts.
    packages = scratch / "packages"
    subprocess.run([str(python), "-I", "-B", "-m", "pip", "--isolated", "install", "--no-cache-dir",
                    "--no-compile", "--require-hashes", "--only-binary=:all:", *wheel_source,
                    "--target", str(packages), "-r", str(MAC_SOURCES / "requirements-arm64.txt")], check=True)
    site = home / "lib/python3.13/site-packages"
    for item in packages.iterdir():
        if item.name != "bin":
            item.rename(site / item.name)
    # Static archives are build-time inputs. The app links the shared Python library.
    for lib in (home / "lib").rglob("libpython*.a"):
        lib.unlink()
    return home


def make_release(out: Path, runtime: Path | None, wheels: Path | None) -> Path:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise SystemExit("Build the macOS ARM64 release on Apple Silicon.")
    out.mkdir(parents=True, exist_ok=True)
    filename = f"PS5OrbitalsBuilder-v{__version__}-macos-arm64.zip"
    # Build outside Finder-synced folders where metadata may reappear during signing.
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory(dir=out) as pending:
        scratch = Path(directory).resolve()
        app = scratch / f"{APP_NAME}.app"
        contents = app / "Contents"
        resources = contents / "Resources"
        macos = contents / "MacOS"
        resources.mkdir(parents=True)
        macos.mkdir()
        # Use the same game-free project payload and notices as the Linux release.
        staged = stage_appdir(scratch / "stage", bundle_runtime_lib=False)
        (staged / "usr/share/orbitals-ps5-recomp").rename(resources / "project")
        icon = write_app_icon(PROJECT_ROOT / "builder/assets/builder-icon.png", resources)
        home = install_python(resources, scratch, runtime, wheels)
        subprocess.run(["/usr/bin/xcrun", "clang", "-arch", "arm64", "-mmacosx-version-min=14.4",
                        "-fobjc-arc", "-framework", "Foundation", "-I", str(home / "include/python3.13"),
                        "-L", str(home / "lib"), "-Wl,-rpath,@executable_path/../Resources/python/lib",
                        "-lpython3.13", str(MAC_SOURCES / "main.m"), "-o", str(macos / "Builder")], check=True)
        with (contents / "Info.plist").open("wb") as fp:
            plistlib.dump({
                "CFBundleExecutable": "Builder", "CFBundleIconFile": icon.name,
                "CFBundleIdentifier": "io.github.zenkhalil.orb-ps5-recomp.builder",
                "CFBundleName": APP_NAME, "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__,
                "LSMinimumSystemVersion": "14.4", "NSHighResolutionCapable": True,
            }, fp)
        # Finder metadata inherited from a checkout can prevent code signing.
        subprocess.run(["/usr/bin/xattr", "-cr", str(app)], check=True)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        zipped = Path(pending) / filename
        subprocess.run(["/usr/bin/ditto", "-c", "-k", "--norsrc", "--keepParent", str(app), str(zipped)],
                       check=True)
        checksum = Path(pending) / (filename + ".sha256")
        checksum.write_text(f"{digest(zipped)}  {filename}\n", encoding="ascii")
        os.replace(zipped, out / filename)
        os.replace(checksum, out / checksum.name)
    return out / filename


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "out")
    parser.add_argument("--runtime-archive", type=Path, help="Use the pinned Python release from disk.")
    parser.add_argument("--wheel-dir", type=Path, help="Install only pinned wheels from this directory.")
    args = parser.parse_args()
    print(make_release(args.out, args.runtime_archive, args.wheel_dir))
