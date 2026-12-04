import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def resources(tmp_path_factory):
    cc = shutil.which("cc")
    if not cc:
        pytest.skip("a C compiler is required for the FrameGen resource test")
    probe = subprocess.run([cc, "-E", "-x", "c", "-"], input="#include <vulkan/vulkan.h>",
                           text=True, capture_output=True)
    if probe.returncode:
        pytest.skip("Vulkan headers are required for the FrameGen resource test")
    tmp = tmp_path_factory.mktemp("fg-resources")
    source = (ROOT / "ps5/orbitals_fg_ps5.c").read_text()
    images = source[source.index("typedef struct {"):source.index("static VkShaderModule fg_mod")]
    init = source[source.index("void orbitals_fg_shutdown"):source.index("    VkDescriptorSetLayoutBinding b_luma")]
    # Stop at pipeline setup. Keep the actual release and fallback paths in the fixture.
    (tmp / "resources.inc").write_text(images + init + "    return 1;\n}\n")
    binary = tmp / "resources"
    subprocess.run([cc, "-std=c11", "-I", tmp, ROOT / "tests/native/framegen_resources.c", "-o", binary], check=True)
    return binary


@pytest.mark.parametrize("stage", ["image", "allocation", "bind", "view", "buffer", "buffer-allocation", "buffer-bind"])
def test_framegen_releases_resources_and_retries(resources, stage):
    subprocess.run([resources, stage], check=True)
