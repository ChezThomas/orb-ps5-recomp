"""Regression tests for PS5 real thread priorities, Vulkan device WB defaults, and Orbitals L3+R3 HUD."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_ps5_real_thread_priorities_wired() -> None:
    win_h = (ROOT / "ps5" / "nvn_compat" / "windows.h").read_text(encoding="utf-8")
    aud_c = (ROOT / "ps5" / "orbitals_audio_ps5.c").read_text(encoding="utf-8")
    build_rt = (ROOT / "scripts" / "build_orbitals_ps5.py").read_text(encoding="utf-8")

    assert "scePthreadSetprio(pt, ps5_prio)" in win_h
    assert "scePthreadSetprio(pthread_self(), 620)" in aud_c
    assert "ps5_nx_prio_" in build_rt
    assert "scePthreadSetprio(pthread_self(), 660)" in build_rt


def test_entry_sets_device_wb_and_256mb_staging() -> None:
    entry_c = (ROOT / "ps5" / "orbitals_entry_ps5.c").read_text(encoding="utf-8")
    assert 'setenv("NXRT_VK_WB_BASE_DEVICE", "1", 0);' in entry_c
    assert 'setenv("NXRT_VK_STAGING_MB", "256", 0);' in entry_c
    assert 'setenv("NXRT_VK_PHASES", "0", 0);' in entry_c


def test_orbitals_hud_and_backend_hook_present() -> None:
    hud_h = (ROOT / "ps5" / "orbitals_hud_ps5.h").read_text(encoding="utf-8")
    hud_c = (ROOT / "ps5" / "orbitals_hud_ps5.c").read_text(encoding="utf-8")
    hud_f = (ROOT / "ps5" / "orbitals_hud.frag").read_text(encoding="utf-8")
    back_c = (ROOT / "ps5" / "orbitals_backend_ps5.c").read_text(encoding="utf-8")
    build_nvn = (ROOT / "scripts" / "build_nvn_ps5.py").read_text(encoding="utf-8")

    assert "ORBITALS_HUD_W = 960" in hud_h
    assert "draw_orbitals_starburst" in hud_c
    assert "draw_chamfer_panel" in hud_c
    assert "ORBITALS // PS5 CONTROL DECK" in hud_c or "// PS5 CONTROL DECK" in hud_c
    assert "sampler2D hud_tex" in hud_f
    assert "orbitals_hud_update_pad" in back_c
    assert "orbitals_hud_frag_spv" in build_nvn
    assert "orbitals_hud_note_gpu_ms" in build_nvn
