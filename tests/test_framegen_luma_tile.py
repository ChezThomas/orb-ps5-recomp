"""Check texture reads in the compiled optical-flow pass."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SHADER = Path(__file__).resolve().parents[1] / "ps5" / "shaders" / "fg_flow.comp"


def test_search_reuses_workgroup_luma(tmp_path):
    glslang = shutil.which("glslang") or shutil.which("glslangValidator")
    disassembler = shutil.which("spirv-dis")
    if not glslang or not disassembler:
        pytest.skip("glslang and spirv-dis are required to inspect the shader")
    binary = tmp_path / "flow.spv"
    subprocess.run([glslang, "-V", "--target-env", "vulkan1.3", "-o", binary, SHADER], check=True)
    code = subprocess.check_output([disassembler, binary], text=True)
    functions = dict(re.findall(r"^\s*%(\w+) = OpFunction (.*?)OpFunctionEnd", code, re.M | re.S))
    search = next(body for name, body in functions.items() if name.startswith("block_sad_"))
    assert "OpImageSample" not in search
    load = next(body for name, body in functions.items() if name.startswith("load_luma_tile_"))
    assert load.count("OpImageSample") == 2
    assert "OpControlBarrier" in load


def test_partial_workgroups_fill_the_tile_before_pixels_return():
    main = SHADER.read_text().split("void main()", 1)[1]
    load = main.index("load_luma_tile(")
    bounds = main.index("if (gid.x >= w || gid.y >= h) return;")
    assert load < bounds < main.index("block_sad(")
