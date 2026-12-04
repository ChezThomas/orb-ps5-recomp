"""Regression tests for PS5 NVN hot-path guard performance and safety."""

from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_nvn_guard_uses_zero_syscall_sigsetjmp() -> None:
    guard_h = (ROOT / "ps5" / "nvn_compat" / "nvn_guard.h").read_text(encoding="utf-8")
    assert "sigsetjmp(gb_ps5_, 0)" in guard_h, "NVN_GUARDED must pass savemask=0 to avoid sigprocmask syscalls"
    assert "sigsetjmp(gb_ps5_, 1)" not in guard_h


def test_vm_fault_handler_keeps_nodefer_and_safe_dmem_order() -> None:
    vm_c = (ROOT / "ps5" / "orbitals_vm_ps5.c").read_text(encoding="utf-8")
    assert "SA_NODEFER" in vm_c
    # Lazy DMEM demand-commit must remain before NVN dirty-page hook, and no eager back_range on mprotect
    idx_dmem = vm_c.find("/* 1) Lazy DMEM demand-commit FIRST")
    idx_nvn = vm_c.find("/* 2) NVN write-protect dirty tracker")
    assert idx_dmem != -1 and idx_nvn != -1 and idx_dmem < idx_nvn
    assert "orbitals_vm_dirty_mprotect" not in vm_c


def test_build_nvn_tracks_compat_headers_mtime() -> None:
    spec = importlib.util.spec_from_file_location("build_nvn_ps5", ROOT / "scripts" / "build_nvn_ps5.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert hasattr(mod, "compat_headers_mtime")
    assert mod.compat_headers_mtime() > 0.0


def test_framegen_scene_cut_precedes_motion_search_and_warp() -> None:
    shaders = ROOT / "ps5" / "shaders"
    flow = (shaders / "fg_flow.comp").read_text().split("void main()", 1)[1]
    warp = (shaders / "fg_warp.comp").read_text().split("void main()", 1)[1]
    for shader, first_motion_read in ((flow, "block_sad("), (warp, "texture(u_flow_tex")):
        bypass = shader.index("if (is_scene_cut())")
        assert bypass < shader.index("return;", bypass) < shader.index(first_motion_read)


def test_cutoff_changes_rebuild_both_shaders(tmp_path, monkeypatch) -> None:
    from scripts import build_nvn_ps5 as build

    if not (shutil.which("glslang") or shutil.which("glslangValidator")):
        pytest.skip("glslang is required to compile FrameGen shaders")
    ps5 = tmp_path / "ps5"
    shaders = shutil.copytree(ROOT / "ps5" / "shaders", ps5 / "shaders")
    monkeypatch.setattr(build, "PS5_DIR", ps5)
    nvn = tmp_path / "nvn"
    (nvn / "vk" / "shaders").mkdir(parents=True)
    out = tmp_path / "generated"
    out.mkdir()
    build.build_builtin_shaders(nvn, out)

    headers = [out / "fg_flow_comp.h", out / "fg_warp_comp.h"]
    before = [header.read_bytes() for header in headers]
    cutoff = shaders / "fg_scene_cut.glsl"
    cutoff.write_text(cutoff.read_text().replace("> pc.cut_thresh", ">= pc.cut_thresh"))
    newer = max(header.stat().st_mtime for header in headers) + 1
    os.utime(cutoff, (newer, newer))
    build.build_builtin_shaders(nvn, out)
    assert all(header.read_bytes() != old for header, old in zip(headers, before))
