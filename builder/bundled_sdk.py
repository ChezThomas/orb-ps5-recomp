"""Install the packaged (or downloaded) open-source Linux PS5 SDK in the WSL user's cache."""
import hashlib
import os
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from builder import PROJECT_ROOT

ARCHIVE = "ps5-kit-v1.tar.zst"
DIGEST = "57f1c2a98b915eae28435387452bb91979a6b14847ffc9cc42a94903a4596081"
URL = "https://github.com/Cloudiny/orb-ps5-recomp/releases/download/ps5-kit-v1/" + ARCHIVE


def _download_sdk_archive(cache: Path) -> Path:
    dest = cache / ARCHIVE
    if dest.is_file():
        with dest.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == DIGEST:
                return dest
        dest.unlink(missing_ok=True)
    print(f"[SDK] Downloading open-source {ARCHIVE} (~123 MiB, first launch only)...", flush=True)
    temp = dest.with_suffix(dest.suffix + ".partial")
    try:
        with urllib.request.urlopen(URL, timeout=300) as resp, temp.open("wb") as out:
            shutil.copyfileobj(resp, out, 1024 * 1024)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise RuntimeError(
            f"Unable to download open-source PS5 SDK ({URL}). "
            "Check your internet connection or point the SDK field to a local ps5-kit folder."
        ) from exc
    with temp.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != DIGEST:
            temp.unlink(missing_ok=True)
            raise ValueError("Downloaded PS5 SDK checksum failed. Please retry.")
    temp.replace(dest)
    return dest


def installed_sdk(*, allow_download: bool = True):
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "orbitals-builder"
    destination = cache / DIGEST
    if destination.is_dir():
        return destination
    cache.mkdir(parents=True, exist_ok=True)
    archive = PROJECT_ROOT / ARCHIVE
    if not archive.is_file():
        if not allow_download:
            return None
        archive = _download_sdk_archive(cache)
    print(f"[SDK] Verifying & extracting {ARCHIVE}...", flush=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        stage = Path(temp) / "sdk"
        stage.mkdir()
        with archive.open("rb") as stream:
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            if digest.hexdigest() != DIGEST:
                raise ValueError("Bundled SDK checksum failed. Extract a fresh copy of the Windows ZIP.")
            stream.seek(0)
            proc = subprocess.run(["tar", "-x", "--zstd", "-f", "-", "-C", str(stage)],
                                  stdin=stream, stderr=subprocess.PIPE, text=True)
            if proc.returncode:
                raise RuntimeError(f"Unable to extract the bundled SDK. Check disk space and install zstd in WSL. {proc.stderr.strip()}")
        try:
            stage.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
    print("[SDK] Open-source PS5 Homebrew SDK ready.", flush=True)
    return destination
