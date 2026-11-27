"""Regression tests for PS5 NVN hot-path guard performance and safety."""

from __future__ import annotations

import importlib.util
from pathlib import Path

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
