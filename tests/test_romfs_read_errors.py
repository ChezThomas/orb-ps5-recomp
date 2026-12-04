import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.build_orbitals_ps5 import DEFAULT_UPSTREAM, stage_runtime_sources


@pytest.fixture(scope="module")
def storage_reader(tmp_path_factory):
    cc = shutil.which("cc")
    if os.name != "posix" or not cc:
        pytest.skip("requires a POSIX host C compiler")
    work = tmp_path_factory.mktemp("romfs_read_errors")
    staged = stage_runtime_sources(DEFAULT_UPSTREAM, work / "staged")
    root = Path(__file__).resolve().parents[1]
    runtime = DEFAULT_UPSTREAM / "runtime"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    binary = work / "reader"
    subprocess.run([cc, "-std=gnu11", "-O2", "-fshort-wchar", "-ffunction-sections",
                    "-fdata-sections", strip, "-I", staged, "-I", root / "ps5", "-I", runtime,
                    root / "tests/native/romfs_read_errors.c", runtime / "ipc.c", "-pthread",
                    "-o", binary], check=True)
    return binary


@pytest.mark.parametrize(("backend", "scenario"), [
    ("folder", "missing"), ("folder", "pinned"), ("folder", "truncated"), ("image", "truncated"),
    ("folder", "partial"), ("image", "partial"),
    ("folder", "io-error"), ("image", "io-error"),
])
def test_storage_read_result(storage_reader, tmp_path, backend, scenario):
    subprocess.run([storage_reader, backend, scenario], cwd=tmp_path, check=True, timeout=10)
