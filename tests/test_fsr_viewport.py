"""Check the push constants sent by the PS5 direct-present path."""

import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import build_nvn_ps5 as build

NVN = Path(__file__).resolve().parents[1] / "third_party/upstream/runtime/nvn"


def test_direct_present_keeps_fsr_viewport(tmp_path):
    cc = shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("a C compiler is required to exercise the staged presenter")
    staged = build.stage_patched_nvn_file(NVN / "vk/vk_present.c", tmp_path).read_text()
    draw = staged.split("if (fg_res_ > 0) {", 1)[1].split("} else {", 1)[1]
    setup = draw.split("VkDescriptorSet sets_[2]", 1)[0]
    src = tmp_path / "viewport.c"
    src.write_text('''
        static int check(float mode, float W, float H, float vw, float vh, int hud_on_) {
            float pc[12] = {0, 0, 1, 1, mode, 0, 960, 720, 0.5f, vw, vh, 0};
        ''' + setup + '''
            if (pc[11] != hud_on_) return 1;
            if (mode == 3.0f)
                return pc[9] != vw || pc[10] != vh || pc[6] != W || pc[7] != H;
            return pc[9] != W || pc[10] != H || pc[6] != 960 || pc[7] != 720;
        }
        int main(void) {
            for (int hud = 0; hud <= 1; ++hud) {
                for (int mode = 0; mode <= 3; ++mode) {
                    if (check(mode, 1920, 1080, 1440, 1080, hud) ||
                        check(mode, 1920, 1080, 1920, 810, hud) ||
                        check(mode, 1920, 1080, 1920, 1080, hud)) return 1;
                }
            }
            return 0;
        }
    ''')
    runner = tmp_path / "viewport"
    subprocess.run([cc, src, "-o", runner], check=True)
    subprocess.run([runner], check=True)


def test_staged_fsr_shader_uses_independent_hud_extent(tmp_path):
    if not (shutil.which("glslang") or shutil.which("glslangValidator")):
        pytest.skip("glslang is required to compile the present shader")
    build.build_builtin_shaders(NVN, tmp_path)
    frag = (tmp_path / "present_ps5.frag").read_text()
    assert "pc.misc.x == 3.0 ? pc.misc.zw : pc.sharp.yz" in frag
    assert "gl_FragCoord.xy / max(display_size," in frag
    assert "vec2 outputSize = pc.sharp.yz;" in (NVN / "vk/shaders/fidelityfx/present_easu.glsl").read_text()
