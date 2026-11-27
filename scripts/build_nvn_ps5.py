#!/usr/bin/env python3
# orbitals-ps5-recomp — Cross-compile upstream OrbitalsPCRecomp/runtime/nvn -> libnvn_ps5.a.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds the Vulkan NVN2 renderer (runtime/nvn/) for PlayStation 5 without modifying upstream."""

from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPSTREAM = PROJECT_ROOT.parent / "orbitals-pc-recomp"
SDK_ROOT = PROJECT_ROOT / "third_party" / "ps5-sdk"
PS5_DIR = PROJECT_ROOT / "ps5"
COMPAT_INC = PS5_DIR / "nvn_compat"


def write_if_changed(path: Path, text: str) -> None:
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def stage_vulkan_headers(include_dir: Path, upstream: Path) -> Path:
    include_dir.mkdir(parents=True, exist_ok=True)
    candidates = [
        upstream / "runtime" / "edenvk" / "deps" / "vulkan-headers" / "include" / "vulkan",
        Path("/usr/include/vulkan"),
    ]
    vk_src = next((c for c in candidates if (c / "vulkan.h").is_file()), None)
    if vk_src is None:
        raise FileNotFoundError("Could not locate vulkan/vulkan.h")
    dst = include_dir / "vulkan"
    if dst.is_symlink():
        if dst.readlink() != vk_src:
            dst.unlink()
            dst.symlink_to(vk_src)
    elif not dst.exists():
        dst.symlink_to(vk_src)

    vk_video_candidates = [
        vk_src.parent / "vk_video",
        Path("/usr/include/vk_video"),
    ]
    vv_src = next((c for c in vk_video_candidates if c.is_dir()), None)
    if vv_src is not None:
        vv_dst = include_dir / "vk_video"
        if vv_dst.is_symlink():
            if vv_dst.readlink() != vv_src:
                vv_dst.unlink()
                vv_dst.symlink_to(vv_src)
        elif not vv_dst.exists():
            vv_dst.symlink_to(vv_src)
    return include_dir


def build_builtin_shaders(nvn_dir: Path, out_dir: Path) -> None:
    glslang = shutil.which("glslang") or shutil.which("glslangValidator")
    if not glslang:
        raise FileNotFoundError("glslang or glslangValidator is required to compile built-in NVN shaders")
    shader_dir = nvn_dir / "vk" / "shaders"
    fsr_inputs = list((shader_dir / "fidelityfx").glob("*")) if (shader_dir / "fidelityfx").is_dir() else []
    for f in sorted(shader_dir.iterdir()):
        if not f.is_file():
            continue
        name = f.name
        if name.startswith("test_") and name != "test_fill.comp":
            continue
        var = name.replace(".", "_")
        out = out_dir / f"{var}.h"
        inputs = [f, *fsr_inputs] if name == "present.frag" else [f]
        if out.is_file() and out.stat().st_mtime >= max(p.stat().st_mtime for p in inputs):
            continue
        r = subprocess.run(
            [glslang, "-V", "--target-env", "vulkan1.3", "--vn", f"{var}_spv", "-o", str(out), str(f)],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise SystemExit(f"glslang failed on {name}:\n{r.stdout}{r.stderr}")


def compat_headers_mtime() -> float:
    mtimes = [p.stat().st_mtime for p in COMPAT_INC.glob("*.h") if p.is_file()]
    plat_h = PS5_DIR / "orbitals_plat_ps5.h"
    if plat_h.is_file():
        mtimes.append(plat_h.stat().st_mtime)
    return max(mtimes) if mtimes else 0.0


def stage_patched_nvn_file(src: Path, staged_dir: Path) -> Path:
    """Apply minimal PS5 FreeBSD/DMEM/16K-page overrides into build/nvn_ps5/staged/ without touching upstream."""
    name = src.name
    if name not in ("hle_nvn.c", "vk_mem.c", "nxs_rt.c", "vk_shader.c", "vk_pipe.c", "vk_present.c"):
        return src

    text = src.read_text(encoding="utf-8")
    if name == "hle_nvn.c":
        # Enable built-in C SHA-256 (upstream gates it on __linux__)
        text = text.replace(
            "#ifdef __linux__\n/* Linux: a plain SHA-256",
            "#if 1\n/* PS5/Linux: a plain SHA-256",
            1,
        )
    elif name == "vk_mem.c":
        # 1) Match PS5 16 KiB hardware page size (getpagesize() == 16384)
        text = text.replace("enum { PAGE = 4096,", "enum { PAGE = 16384,", 1)
        text = text.replace("((key >> 12) * 0x9E3779B1u)", "((key >> 14) * 0x9E3779B1u)", 1)
        # 2) Shrink writeback ring from 256 MiB -> 64 MiB for PS5 memory headroom
        text = text.replace("enum { WR_SIZE = 256u << 20 };", "enum { WR_SIZE = 64u << 20 };", 1)
        # 3) PS5 is UMA (DMEM is DEVICE_LOCAL): do not avoid DEVICE_LOCAL for staging ring / overflow
        text = text.replace(
            "VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,",
            "VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, 0,",
        )
    elif name == "nxs_rt.c":
        # 1) Fix mkdirs() skipping first 3 chars (Windows "C:\") on POSIX "/data/..." paths
        text = text.replace("for (wchar_t *p = w + 3; *p; p++)", "for (wchar_t *p = w + 1; *p; p++)", 1)
        # 2) Add O(log N) single-file orbitals_shaders.pack reader (avoids 45k loose files on PS5 UFS)
        pack_code = """
/* ---- PS5 single-file indexed shader pack (orbitals_shaders.pack) ---- */
typedef struct __attribute__((packed)) {
    char key[16];
    uint64_t spv_off;
    uint32_t spv_len;
    uint64_t json_off;
    uint32_t json_len;
} nxs_pack_ent;
static int g_pack_fd = -1;
static uint32_t g_pack_count = 0;
static char g_pack_chain[17];
static nxs_pack_ent *g_pack_idx = NULL;

static void nxs_pack_try_open(const char *cache_dir) {
    if (g_pack_fd >= 0 || !cache_dir || !*cache_dir) return;
    char p[1200];
    snprintf(p, sizeof p, "%s/orbitals_shaders.pack", cache_dir);
    int fd = open(p, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return;
    uint8_t hdr[64];
    if (pread(fd, hdr, 64, 0) != 64 || memcmp(hdr, "NXSPACK1", 8) != 0) { close(fd); return; }
    uint32_t cnt = 0;
    memcpy(&cnt, hdr + 8, 4);
    if (cnt == 0 || cnt > 200000u) { close(fd); return; }
    nxs_pack_ent *idx = (nxs_pack_ent *)malloc((size_t)cnt * sizeof(nxs_pack_ent));
    if (!idx) { close(fd); return; }
    size_t idx_bytes = (size_t)cnt * sizeof(nxs_pack_ent);
    if ((size_t)pread(fd, idx, idx_bytes, 64) != idx_bytes) { free(idx); close(fd); return; }
    memcpy(g_pack_chain, hdr + 16, 16);
    g_pack_chain[16] = 0;
    g_pack_idx = idx;
    g_pack_count = cnt;
    g_pack_fd = fd;
    LOG("[nxs] PS5 shader pack loaded: %u shaders (chain %s) from %s", cnt, g_pack_chain, p);
}

static int nxs_pack_load(ent *e) {
    if (g_pack_fd < 0 || !g_pack_idx || !g_pack_count) return 0;
    uint32_t lo = 0, hi = g_pack_count;
    const nxs_pack_ent *hit = NULL;
    while (lo < hi) {
        uint32_t mid = lo + (hi - lo) / 2;
        int cmp = memcmp(g_pack_idx[mid].key, e->key, 16);
        if (cmp == 0) { hit = &g_pack_idx[mid]; break; }
        if (cmp < 0) lo = mid + 1;
        else hi = mid;
    }
    if (!hit || hit->spv_len < 20 || (hit->spv_len & 3) || !hit->json_len) return 0;
    char *s = (char *)malloc(hit->spv_len);
    char *j = (char *)malloc(hit->json_len + 1);
    if (!s || !j) { free(s); free(j); return 0; }
    if ((size_t)pread(g_pack_fd, s, hit->spv_len, (off_t)hit->spv_off) != hit->spv_len ||
        (size_t)pread(g_pack_fd, j, hit->json_len, (off_t)hit->json_off) != hit->json_len) {
        free(s); free(j); return 0;
    }
    j[hit->json_len] = 0;
    e->sh = (nxs_shader){{0}, (const uint8_t *)s, hit->spv_len, j, hit->json_len};
    snprintf(e->sh.key, sizeof e->sh.key, "%s", e->key);
    e->state = E_FOUND;
    g_n.keys++;
    return 1;
}
"""
        text = text.replace(
            "static int chain_of(char *out, size_t n) {",
            pack_code + "\nstatic int chain_of(char *out, size_t n) {\n    if (g_pack_fd >= 0 && g_pack_chain[0]) { snprintf(out, n, \"%s\", g_pack_chain); return 1; }",
            1,
        )
        text = text.replace(
            "static int load(ent *e) {   // g_lk held: the cache's entry, when it exists and its chain is the cache's",
            "static int load(ent *e) {   // g_lk held: PS5 pack fast-path first, then loose vk/ fallback\n    if (nxs_pack_load(e)) return 1;",
            1,
        )
        text = text.replace(
            "static BOOL CALLBACK init_once(",
            "static int g_pack_fd;\nstatic void nxs_pack_try_open(const char *cache_dir);\nstatic BOOL CALLBACK init_once(",
            1,
        )
        text = text.replace(
            "    g_on = *g_cache && isdir(g_cache);",
            "    if (*g_cache) nxs_pack_try_open(g_cache);\n    g_on = *g_cache && (g_pack_fd >= 0 || isdir(g_cache));",
            1,
        )
    elif name == "vk_shader.c":
        # Normalize path separator in raw fopen("%s\\%s.spv")
        text = text.replace('"%s\\\\%s.spv"', '"%s/%s.spv"')
    elif name == "vk_pipe.c":
        # Handle both '/' and '\\' when constructing pipeline manifest path
        text = text.replace(
            "wchar_t *s = wcsrchr(out, L'\\\\');",
            "wchar_t *s = wcsrchr(out, L'\\\\'); if (!s) s = wcsrchr(out, L'/');",
            1,
        )
    elif name == "vk_present.c":
        # Avoid Windows-only <windows.h> / high-res timer edge cases if any; keep clean
        pass

    dst = staged_dir / name
    write_if_changed(dst, text)
    return dst


def build_nvn(upstream: Path, out_dir: Path, sdk_root: Path, jobs: int) -> Path:
    kit = sdk_root / "kit"
    tools = sdk_root / "tools" / "bin"
    info = json.loads((kit / "kit.json").read_text(encoding="utf-8"))
    place = lambda s: s.replace("{kit}", str(kit))

    clang = str(tools / "clang")
    clangxx = str(tools / "clang++") if (tools / "clang++").is_file() else clang
    ar = str(tools / "llvm-ar") if (tools / "llvm-ar").is_file() else (shutil.which("llvm-ar") or "ar")

    nvn_dir = upstream / "runtime" / "nvn"
    out_dir.mkdir(parents=True, exist_ok=True)
    staged_dir = out_dir / "staged"
    vk_inc = stage_vulkan_headers(out_dir / "vk_inc", upstream)
    build_builtin_shaders(nvn_dir, out_dir)

    target_flags = [place(f) for f in info["target_flags"]]
    inc_flags = [
        f"-I{COMPAT_INC}",
        f"-I{PS5_DIR}",
        f"-I{nvn_dir / 'host'}",
        f"-I{nvn_dir / 'gfx'}",
        f"-I{nvn_dir / 's2tex'}",
        f"-I{nvn_dir / 'gen'}",
        f"-I{nvn_dir / 'vk'}",
        f"-I{out_dir}",
        "-isystem",
        str(vk_inc),
    ]

    c_flags = target_flags + [
        "-std=gnu17",
        "-march=znver2",
        "-mfma",
        "-ffp-contract=off",
        "-O2",
        "-g0",
        "-w",
        "-fno-strict-aliasing",
        "-fms-extensions",
        "-ffunction-sections",
        "-fdata-sections",
        "-D_USE_MATH_DEFINES",
        "-DWIN32_LEAN_AND_MEAN",
        "-DNXRT_GFX_VK",
        "-include",
        "stddef.h",
        "-include",
        "windows.h",
        "-include",
        "posix_win.h",
        "-include",
        "nvn_guard.h",
        "-Dplat_sleep_ns=nvn_plat_sleep_ns",
        "-Dplat_yield=nvn_plat_yield",
        "-Dguest_ns=nvn_guest_ns",
        "-Dg_t0_ns=nvn_g_t0_ns",
    ] + inc_flags

    astc_flags = target_flags + [
        "-x",
        "c++",
        "-std=gnu++17",
        "-march=znver2",
        "-mavx2",
        "-mfma",
        "-mpopcnt",
        "-mf16c",
        "-O2",
        "-g0",
        "-w",
        "-ffunction-sections",
        "-fdata-sections",
        "-DASTCENC_NEON=0",
        "-DASTCENC_SVE=0",
        "-DASTCENC_SSE=41",
        "-DASTCENC_AVX=2",
        "-DASTCENC_X86_GATHERS=0",
        "-DASTCENC_POPCNT=1",
        "-DASTCENC_F16C=1",
    ]

    cpp_flags = target_flags + [
        "-x",
        "c++",
        "-std=gnu++17",
        "-fexceptions",
        "-march=znver2",
        "-mavx2",
        "-mfma",
        "-O2",
        "-g0",
        "-w",
        "-ffunction-sections",
        "-fdata-sections",
        "-include",
        "stddef.h",
        "-include",
        "windows.h",
    ] + inc_flags

    skip_names = {"vk_window.c", "vk_window_hwnd.c", "vk_window_x11.c", "nvn_host.c"}
    sources: list[Path] = [
        stage_patched_nvn_file(nvn_dir / "hle_nvn.c", staged_dir),
        PS5_DIR / "orbitals_nvn_host_ps5.c",
        PS5_DIR / "orbitals_vk_window_ps5.c",
    ]
    for sub in ("host", "gfx", "s2tex", "gen", "vk"):
        d = nvn_dir / sub
        for f in sorted(list(d.glob("*.c")) + list(d.glob("*.cpp"))):
            if f.name in skip_names:
                continue
            sources.append(stage_patched_nvn_file(f, staged_dir))
    for f in sorted((nvn_dir / "vk" / "third_party").glob("*/*.cpp")):
        sources.append(f)

    t0 = time.time()
    hdr_mtime = compat_headers_mtime()

    def _compile_one(src: Path) -> tuple[Path, str | None]:
        rel_id = src.name if src.parent in (PS5_DIR, staged_dir) else src.relative_to(nvn_dir).as_posix().replace("/", "_")
        obj = out_dir / (rel_id.replace(".", "_") + ".o")
        dep = out_dir / (rel_id.replace(".", "_") + ".d")
        req_mtime = max(src.stat().st_mtime, hdr_mtime)
        if obj.is_file() and obj.stat().st_mtime >= req_mtime and obj.stat().st_size > 0:
            return obj, None
        is_cpp = src.suffix == ".cpp"
        is_astc = "astcenc" in src.as_posix()
        if is_astc:
            cmd = [clangxx, *astc_flags, "-MMD", "-MF", str(dep), "-c", str(src), "-o", str(obj)]
        elif is_cpp:
            cmd = [clangxx, *cpp_flags, "-MMD", "-MF", str(dep), "-c", str(src), "-o", str(obj)]
        else:
            cmd = [clang, *c_flags, "-MMD", "-MF", str(dep), "-c", str(src), "-o", str(obj)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            return obj, f"{src}:\n{(res.stdout + res.stderr)[-3000:]}"
        return obj, None

    print(f"[nvn] Cross-compiling {len(sources)} NVN Vulkan sources for PS5 (jobs={jobs})...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        results = list(ex.map(_compile_one, sources))

    bad = [err for _, err in results if err]
    if bad:
        print("\n".join(bad[:5]), file=sys.stderr)
        raise SystemExit(f"[nvn] {len(bad)} files failed to compile")

    objs = [obj for obj, _ in results]
    lib = out_dir / "libnvn_ps5.a"
    rsp = out_dir / "nvn_objs.rsp"
    rsp.write_text("\n".join(f'"{o.as_posix()}"' for o in objs) + "\n", encoding="utf-8")
    tmp = out_dir / "libnvn_ps5.a.tmp"
    tmp.unlink(missing_ok=True)
    subprocess.run([ar, "rcs", str(tmp), f"@{rsp}"], check=True)
    tmp.replace(lib)
    print(f"[ok] {lib} ready ({len(objs)} objects, {lib.stat().st_size / (1024*1024):.1f} MiB, {time.time() - t0:.1f}s)")
    return lib


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Cross-compile OrbitalsPCRecomp runtime/nvn for PS5.")
    ap.add_argument("--upstream", type=Path, default=DEFAULT_UPSTREAM)
    ap.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "build" / "nvn_ps5")
    ap.add_argument("--sdk", type=Path, default=SDK_ROOT)
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args(argv)
    build_nvn(args.upstream.resolve(), args.out_dir.resolve(), args.sdk.resolve(), args.jobs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
