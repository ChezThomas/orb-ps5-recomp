import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.build_nvn_ps5 import DEFAULT_UPSTREAM, stage_patched_nvn_file


def test_hud_releases_partial_resources_before_retry(tmp_path):
    cc = shutil.which("cc")
    if not cc:
        pytest.skip("a C compiler is required for the Vulkan resource fixture")
    probe = subprocess.run([cc, "-E", "-x", "c", "-"], input="#include <vulkan/vulkan.h>",
                           text=True, capture_output=True)
    if probe.returncode:
        pytest.skip("the Vulkan headers are required for the resource fixture")
    src = DEFAULT_UPSTREAM / "runtime/nvn/vk/vk_present.c"
    staged = stage_patched_nvn_file(src, tmp_path).read_text()
    start = staged.index("static int ensure_hud_resources(void)")
    (tmp_path / "hud.inc").write_text(staged[start:staged.index("\n}", start) + 2])
    root = Path(__file__).resolve().parents[1]
    fixture = root / "tests/native/hud_resource_retry.c"
    binary = tmp_path / "hud"
    subprocess.run([cc, "-std=c11", "-I", root / "ps5", "-I", tmp_path, fixture, "-o", binary], check=True)
    subprocess.run([binary], check=True)
