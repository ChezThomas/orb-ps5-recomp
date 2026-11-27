from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from scripts import build_orbitals_ps5

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_runtime_core_forces_staged_rt_h(tmp_path: Path) -> None:
    """Every RUNTIME_CORE TU must pre-include staged rt.h so upstream same-dir #include \"rt.h\"
    never shadows PS5's 256 GiB AS_SIZE / 0x40000000 AS_BASE / 0x1000000000 HEAP_BASE."""
    staged = tmp_path / "staged"
    rt_dir = tmp_path / "upstream_runtime"
    staged_rt_h = staged / "rt.h"

    flags = build_orbitals_ps5.runtime_source_cflags(
        base_cflags=["-O2"],
        src=rt_dir / "svc_core.c",
        staged_dir=staged,
        ps5_dir=PROJECT_ROOT / "ps5",
    )
    assert "-D_GNU_SOURCE" in flags
    assert "-include" in flags
    inc_idx = flags.index("-include")
    assert flags[inc_idx + 1] == str(staged_rt_h)

    # Staged files that include upstream headers (e.g. audio.c -> audio.h -> rt.h) also need it
    flags_audio = build_orbitals_ps5.runtime_source_cflags(
        base_cflags=["-O2"],
        src=staged / "audio.c",
        staged_dir=staged,
        ps5_dir=PROJECT_ROOT / "ps5",
    )
    assert "-include" in flags_audio
    assert flags_audio[flags_audio.index("-include") + 1] == str(staged_rt_h)

    # Pure PS5 files (e.g. orbitals_audio_ps5.c) should NOT force-include rt.h
    flags_ps5 = build_orbitals_ps5.runtime_source_cflags(
        base_cflags=["-O2"],
        src=PROJECT_ROOT / "ps5" / "orbitals_audio_ps5.c",
        staged_dir=staged,
        ps5_dir=PROJECT_ROOT / "ps5",
    )
    assert "-include" not in flags_ps5


def test_built_runtime_objects_have_no_stale_128g_as_size() -> None:
    """If PS5 runtime objects are built, verify svc_core.o, audio.o, kernel.o do not embed
    upstream's stale 128 GiB AS_SIZE (0x2000000000 / 0x1ff8000000)."""
    objdump = shutil.which("llvm-objdump")
    rt_build = PROJECT_ROOT / "build" / "runtime_ps5"
    if not objdump or not rt_build.is_dir():
        return
    for name in ("svc_core.o", "audio.o", "kernel.o"):
        obj = rt_build / name
        if not obj.is_file():
            continue
        res = subprocess.run([objdump, "-d", str(obj)], capture_output=True, text=True, check=True)
        for bad in ("$0x2000000000", "$-0x2000000000", "$0x1ff8000000", "$0x3fe"):
            assert bad not in res.stdout, f"{name} still contains stale 128 GiB AS_SIZE constant {bad}"
