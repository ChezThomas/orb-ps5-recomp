"""Exercise display mode selection and FrameGen with a host Vulkan display fixture."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_framegen_respects_selected_refresh_and_user_preference(tmp_path):
    cc = shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("a C compiler is required for the display fixture")
    vk_include = ROOT / "third_party/upstream/runtime/nvn/vk"
    probe = subprocess.run([cc, "-E", "-x", "c", "-I", vk_include, "-"],
                           input='#include "vk_window.h"', text=True, capture_output=True)
    if probe.returncode:
        pytest.skip("Vulkan headers are required for the display fixture")
    config = tmp_path / "fixture_paths.h"
    config.write_text('#include "orbitals_plat_ps5.h"\n#undef ORBITALS_PS5_DATA_ROOT\n'
                      '#define ORBITALS_PS5_DATA_ROOT "."\n')
    runner = tmp_path / "display_refresh"
    subprocess.run([
        cc, "-std=gnu17", "-fshort-wchar", "-I", ROOT / "ps5",
        "-I", vk_include, "-include", config,
        ROOT / "ps5/orbitals_hud_ps5.c", ROOT / "ps5/orbitals_vk_window_ps5.c",
        ROOT / "tests/native/framegen_display_refresh.c", "-lm", "-o", runner,
    ], check=True)
    env = dict(os.environ, ORBITALS_PS5_RES="3840x2160", ORBITALS_PS5_HZ="60", ORBITALS_PS5_FRAMEGEN="1")
    subprocess.run([runner], cwd=tmp_path, env=env, check=True)
