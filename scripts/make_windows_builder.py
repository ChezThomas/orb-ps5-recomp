"""Package the Windows x64 desktop Builder with Pillow and lief==0.17.6."""

from __future__ import annotations

import argparse
import io
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from builder import __version__
from scripts.make_appimage import _file_sha256, stage_appdir

APP = "PS5 Orbitals Builder"
LOCK = ROOT / "scripts" / "windows_runtime.lock"
DEFAULT_OUTPUT = ROOT / "out" / f"PS5OrbitalsBuilder-v{__version__}-windows-x64.zip"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def verified_download(cache: Path, url: str, expected_digest: str) -> Path:
    path = cache / url.rsplit("/", 1)[-1]
    cache.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if _file_sha256(path) != expected_digest:
            raise ValueError(f"Incorrect SHA-256 for cached file {path}. Remove it and retry.")
        return path
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        candidate = Path(temp) / path.name
        with urllib.request.urlopen(url, timeout=60) as response, candidate.open("wb") as target:
            shutil.copyfileobj(response, target)
        if _file_sha256(candidate) != expected_digest:
            raise ValueError(f"Incorrect SHA-256 for download {url}")
        candidate.replace(path)
    return path


def brand_launcher(stub: bytes, image_path: Path, launcher: Path) -> None:
    import lief
    from PIL import Image

    binary = lief.PE.parse(stub)
    manager = binary.resources_manager
    # Keep the original group's resource IDs and languages so Explorer finds every size.
    with Image.open(image_path) as source:
        for old, size in zip(list(manager.icons), ICON_SIZES, strict=True):
            image = source.resize((size, size), Image.Resampling.LANCZOS)
            ico = io.BytesIO()
            image.save(ico, format="ICO", sizes=[(size, size)])
            new = lief.PE.ResourceIcon.from_serialization(ico.getvalue())
            new.id, new.lang, new.sublang = old.id, old.lang, old.sublang
            manager.change_icon(old, new)
    binary.write(str(launcher))


def write_launcher(folder: Path, distlib: zipfile.ZipFile) -> None:
    launcher = folder / f"{APP}.exe"
    brand_launcher(distlib.read("distlib/w64.exe"), ROOT / "builder/assets/builder-icon.png", launcher)
    # distlib's GUI stub runs the appended zipapp with a relocatable interpreter.
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as entry:
        entry.write(ROOT / "scripts" / "windows_gui.py", "__main__.py")
    with launcher.open("ab") as exe:
        exe.write(b"#!<launcher_dir>\\runtime\\pythonw.exe\n")
        exe.write(payload.getvalue())
    license_path = next(name for name in distlib.namelist() if name.endswith("/licenses/LICENSE.txt"))
    (folder / "distlib-LICENSE.txt").write_bytes(distlib.read(license_path))


def build(cache: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        folder = work / APP
        folder.mkdir()
        appdir = stage_appdir(work / "AppDir", bundle_sdk=False, bundle_runtime_lib=False)
        (appdir / "usr" / "share" / "orbitals-ps5-recomp").rename(folder / "project")
        shutil.copyfile(ROOT / "scripts" / "windows_runtime_sources.txt", folder / "RUNTIME-NOTICES.txt")
        runtime = folder / "runtime"
        for line in LOCK.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            digest, url = line.split()
            dependency = verified_download(cache, url, digest)
            with zipfile.ZipFile(dependency) as archive:
                if dependency.name.startswith("distlib-"):
                    write_launcher(folder, archive)
                elif dependency.suffix == ".whl":
                    archive.extractall(runtime / "packages")
                else:
                    archive.extractall(runtime)
        # Isolated mode ignores system Python, the working directory and user site.
        (runtime / "python314._pth").write_bytes(b"python314.zip\r\n.\r\npackages\r\n..\\project\r\n")
        archive = Path(shutil.make_archive(str(work / "release"), "zip", work, APP))
        archive.replace(output)
        output.with_name(output.name + ".sha256").write_text(
            f"{_file_sha256(output)}  {output.name}\n",
            encoding="ascii",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "build" / "windows-downloads")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    build(args.cache, args.out)
    print(args.out)


if __name__ == "__main__":
    main()
