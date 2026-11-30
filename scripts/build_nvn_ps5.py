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
        if name == "present.frag":
            # Stage a PS5 copy of present.frag that alpha-blends set=1 hud_tex in the same single draw pass
            # whenever pc.sharp.w > 0.5 (zero extra pipeline, zero hardware blend quirk on RADV NAVI21).
            pf_src = f.read_text(encoding="utf-8")
            assert "layout(set = 0, binding = 0) uniform sampler2D src;" in pf_src, "present.frag src anchor missing"
            pf_src = pf_src.replace(
                "layout(set = 0, binding = 0) uniform sampler2D src;",
                "layout(set = 0, binding = 0) uniform sampler2D src;\n"
                "layout(set = 1, binding = 0) uniform sampler2D hud_tex;",
                1,
            )
            pf_src = pf_src.replace(
                "void main() {",
                "vec3 compose_hud(vec3 base) {\n"
                "    if (pc.sharp.w > 0.5) {\n"
                "        vec2 huv = gl_FragCoord.xy / max(pc.sharp.yz, vec2(1.0));\n"
                "        vec4 h = texture(hud_tex, huv);\n"
                "        return mix(base, h.rgb, h.a);\n"
                "    }\n"
                "    return base;\n"
                "}\n"
                "void main() {",
                1,
            )
            pf_src = pf_src.replace("o = vec4(texture(src, uv).rgb, 1.0); return;", "o = vec4(compose_hud(texture(src, uv).rgb), 1.0); return;", 1)
            pf_src = pf_src.replace("o = vec4(presentEasu(), 1.0); return;", "o = vec4(compose_hud(presentEasu()), 1.0); return;", 1)
            pf_src = pf_src.replace("o = vec4(mix(mix(a, b, f.x), mix(c, d, f.x), f.y), 1.0);", "o = vec4(compose_hud(mix(mix(a, b, f.x), mix(c, d, f.x), f.y)), 1.0);", 1)
            pf_src = pf_src.replace("o = vec4(c, 1.0);", "o = vec4(compose_hud(c), 1.0);", 1)
            staged_pf = out_dir / "present_ps5.frag"
            write_if_changed(staged_pf, pf_src)
            r = subprocess.run(
                [glslang, "-V", "--target-env", "vulkan1.3", f"-I{shader_dir}", "--vn", f"{var}_spv", "-o", str(out), str(staged_pf)],
                capture_output=True,
                text=True,
            )
            if r.returncode != 0:
                raise SystemExit(f"glslang failed on present_ps5.frag:\n{r.stdout}{r.stderr}")
            continue
        inputs = [f]
        if out.is_file() and out.stat().st_mtime >= max(p.stat().st_mtime for p in inputs):
            continue
        r = subprocess.run(
            [glslang, "-V", "--target-env", "vulkan1.3", "--vn", f"{var}_spv", "-o", str(out), str(f)],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise SystemExit(f"glslang failed on {name}:\n{r.stdout}{r.stderr}")

    hud_frag = PS5_DIR / "orbitals_hud.frag"
    if hud_frag.is_file():
        hud_out = out_dir / "orbitals_hud_frag.h"
        if not hud_out.is_file() or hud_out.stat().st_mtime < hud_frag.stat().st_mtime:
            r = subprocess.run(
                [glslang, "-V", "--target-env", "vulkan1.3", "--vn", "orbitals_hud_frag_spv", "-o", str(hud_out), str(hud_frag)],
                capture_output=True,
                text=True,
            )
            if r.returncode != 0:
                raise SystemExit(f"glslang failed on orbitals_hud.frag:\n{r.stdout}{r.stderr}")

    fg_shader_dir = PS5_DIR / "shaders"
    for fg_name in ("fg_luma.comp", "fg_flow.comp", "fg_warp.comp"):
        fg_src = fg_shader_dir / fg_name
        if not fg_src.is_file():
            continue
        fg_var = fg_name.replace(".", "_")
        fg_out = out_dir / f"{fg_var}.h"
        if not fg_out.is_file() or fg_out.stat().st_mtime < fg_src.stat().st_mtime:
            r = subprocess.run(
                [glslang, "-V", "--target-env", "vulkan1.3", "--vn", f"{fg_var}_spv", "-o", str(fg_out), str(fg_src)],
                capture_output=True,
                text=True,
            )
            if r.returncode != 0:
                raise SystemExit(f"glslang failed on {fg_name}:\n{r.stdout}{r.stderr}")


def compat_headers_mtime() -> float:
    mtimes = [p.stat().st_mtime for p in COMPAT_INC.glob("*.h") if p.is_file()]
    for hname in ("orbitals_plat_ps5.h", "orbitals_hud_ps5.h", "orbitals_fg_ps5.h"):
        hp = PS5_DIR / hname
        if hp.is_file():
            mtimes.append(hp.stat().st_mtime)
    return max(mtimes) if mtimes else 0.0


def stage_patched_nvn_file(src: Path, staged_dir: Path) -> Path:
    """Apply minimal PS5 FreeBSD/DMEM/16K-page overrides into build/nvn_ps5/staged/ without touching upstream."""
    name = src.name
    if name not in ("hle_nvn.c", "vk_dev.c", "vk_mem.c", "vk_tex.c", "nxs_rt.c", "vk_shader.c", "vk_pipe.c", "vk_present.c", "vk_replay.c"):
        return src

    text = src.read_text(encoding="utf-8")
    if name == "hle_nvn.c":
        # Enable built-in C SHA-256 (upstream gates it on __linux__)
        text = text.replace(
            "#ifdef __linux__\n/* Linux: a plain SHA-256",
            "#if 1\n/* PS5/Linux: a plain SHA-256",
            1,
        )
    elif name == "vk_dev.c":
        # Golden Rule 2.2: Enable VK_EXT_external_memory_host on PS5 RADV NAVI21 for zero-copy UMA NVN pools
        text = text.replace(
            '#include "vk_internal.h"',
            '#include "vk_internal.h"\n'
            'int g_ps5_ext_mem_host = 0;\n'
            'PFN_vkGetMemoryHostPointerPropertiesEXT g_ps5_vkGetMemHostProps = NULL;\n'
            'VkDeviceSize g_ps5_host_mem_align = 65536;\n',
            1,
        )
        assert "    free(de);\n" in text, "vk_dev.c free(de) anchor missing"
        text = text.replace(
            "    free(de);\n",
            "    if (has_ext(de, nde, VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME) && !NOEXT(VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME) && nd < 64) {\n"
            "        dexts[nd++] = VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME;\n"
            "        g_ps5_ext_mem_host = 1;\n"
            "    }\n"
            "    free(de);\n",
            1,
        )
        load_anchor = '    if (vkf_load_device(g_vk.dev)) { VKRED("the Vulkan device lacks core entry points"); return -1; }'
        assert load_anchor in text, "vk_dev.c vkf_load_device anchor missing"
        text = text.replace(
            load_anchor,
            load_anchor + "\n"
            "    if (g_ps5_ext_mem_host) {\n"
            "        VkPhysicalDeviceExternalMemoryHostPropertiesEXT emhp_ = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_MEMORY_HOST_PROPERTIES_EXT, NULL, 0};\n"
            "        VkPhysicalDeviceProperties2 pp_emh_ = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, &emhp_};\n"
            "        vkGetPhysicalDeviceProperties2(g_vk.pd, &pp_emh_);\n"
            "        g_ps5_host_mem_align = emhp_.minImportedHostPointerAlignment ? emhp_.minImportedHostPointerAlignment : 65536;\n"
            "        g_ps5_vkGetMemHostProps = (PFN_vkGetMemoryHostPointerPropertiesEXT)vkGetDeviceProcAddr(g_vk.dev, \"vkGetMemoryHostPointerPropertiesEXT\");\n"
            "        VKLOG(\"PS5 UMA external_memory_host: enabled=%d fn=%d minAlign=%llu\", g_ps5_ext_mem_host, g_ps5_vkGetMemHostProps != NULL, (unsigned long long)g_ps5_host_mem_align);\n"
            "    } else {\n"
            "        VKLOG(\"PS5 UMA external_memory_host: NOT advertised by device\");\n"
            "    }",
            1,
        )
    elif name == "vk_mem.c":
        # 1) Match PS5 16 KiB hardware page size (getpagesize() == 16384)
        text = text.replace("enum { PAGE = 4096,", "enum { PAGE = 16384,", 1)
        # 1b) On PS5 (16 KiB HW pages), keep HOT_STREAK = 3 and staggered per-pool cooling every 600 frames:
        # preserves locked 30.00 FPS (60 FPS FrameGen) in cutscenes (<1.5 ms mprotect) while preventing
        # the 49 MB/frame stale hot-page upload bloat observed at HOT_COOL_FRAMES = 1800 in 2P settlement.
        text = text.replace("HOT_STREAK = 3, HOT_COOL_FRAMES = 240", "HOT_STREAK = 3, HOT_COOL_FRAMES = 600", 1)
        text = text.replace("((key >> 12) * 0x9E3779B1u)", "((key >> 14) * 0x9E3779B1u)", 1)
        # 2) Shrink writeback ring from 256 MiB -> 64 MiB for PS5 memory headroom
        text = text.replace("enum { WR_SIZE = 256u << 20 };", "enum { WR_SIZE = 64u << 20 };", 1)
        # 3) PS5 is UMA (DMEM is DEVICE_LOCAL): do not avoid DEVICE_LOCAL for staging ring / overflow
        text = text.replace(
            "VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,",
            "VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, 0,",
        )
        if len(text) > 1000:
            # 4) Stagger hot-page cooling across pools so no single frame ever triggers a mass mprotect storm
            cool_anchor = (
                "    if (frame % HOT_COOL_FRAMES == 0) {   // hot pages cool down: protected again at their next copy; written again, they come back within HOT_STREAK frames\n"
                "        AcquireSRWLockShared(&g_lk);\n"
                "        for (int i = 0; i < g_npool; i++) { pool_t_ *p = g_pool[i]; for (uint64_t k = 0; k < p->npages; k++) if (p->hot[k]) { p->hot[k] = 0; p->up[k] = 0; p->streak[k] = 0; } p->hot_n = 0; }   // copied (and protected) again at the next sync\n"
                "        ReleaseSRWLockShared(&g_lk);\n"
                "    }"
            )
            assert cool_anchor in text, "vk_mem.c hot-cool anchor missing"
            text = text.replace(
                cool_anchor,
                "    {   // PS5: stagger hot-page cooling across pools (1/HOT_COOL_FRAMES per frame) to avoid TLB shootdown spikes\n"
                "        uint64_t slot_ = frame % HOT_COOL_FRAMES;\n"
                "        AcquireSRWLockShared(&g_lk);\n"
                "        for (int i = (int)slot_; i < g_npool; i += HOT_COOL_FRAMES) { pool_t_ *p = g_pool[i]; if (!p->hot_n) continue; for (uint64_t k = 0; k < p->npages; k++) if (p->hot[k]) { p->hot[k] = 0; p->up[k] = 0; p->streak[k] = 0; } p->hot_n = 0; }\n"
                "        ReleaseSRWLockShared(&g_lk);\n"
                "    }",
                1,
            )
            # 5) Hoist pool_find + g_lk outside wd_land's 5,000-block/frame loop and dedupe per-16K pre-writes
            wd_anchor = (
                "    for (uint32_t k = 0; k < n; k++, r += 68) {\n"
                "        uint64_t blk = r[0], m = (uint64_t)r[2] << 32 | r[1]; const uint32_t *a = r + 4;\n"
                "        if (!m || blk >= w->nblk) continue;\n"
                "        uint64_t i0 = 64 * blk + (uint64_t)__builtin_ctzll(m), i1 = 64 * blk + 64 - (uint64_t)__builtin_clzll(m);\n"
                "        dm_guest_write_prepare(g + i0, (size_t)(i1 - i0) * 4);\n"
                "        for (uint64_t mm = m; mm; mm &= mm - 1) { int j = __builtin_ctzll(mm); g[64 * blk + j] = a[j]; changed++; }\n"
                "        AcquireSRWLockShared(&g_lk);\n"
                "        { pool_t_ *p = pool_find((uintptr_t)w->addr, w->len);\n"
                "          if (p) { uint64_t cpg = UINT64_MAX; uint32_t *sp = NULL;\n"
                "              for (uint64_t mm = m; mm; mm &= mm - 1) { int j = __builtin_ctzll(mm); uint64_t off = w->addr + 4 * (64 * blk + j) - p->base;\n"
                "                  if (off / PAGE != cpg) { cpg = off / PAGE; sp = shadow_page(p, cpg); }\n"
                "                  if (sp) sp[(off % PAGE) / 4] = a[j]; } } }\n"
                "        ReleaseSRWLockShared(&g_lk);\n"
                "    }"
            )
            assert wd_anchor in text, "vk_mem.c wd_land loop anchor missing"
            text = text.replace(
                wd_anchor,
                "    { uint64_t last_pg_ = UINT64_MAX;\n"
                "      AcquireSRWLockShared(&g_lk);\n"
                "      pool_t_ *p = pool_find((uintptr_t)w->addr, w->len);\n"
                "      uint64_t cpg = UINT64_MAX; uint32_t *sp = NULL;\n"
                "      for (uint32_t k = 0; k < n; k++, r += 68) {\n"
                "          uint64_t blk = r[0], m = (uint64_t)r[2] << 32 | r[1]; const uint32_t *a = r + 4;\n"
                "          if (!m || blk >= w->nblk) continue;\n"
                "          uint64_t i0 = 64 * blk + (uint64_t)__builtin_ctzll(m), i1 = 64 * blk + 64 - (uint64_t)__builtin_clzll(m);\n"
                "          uintptr_t p0_ = ((uintptr_t)(g + i0)) >> 14, p1_ = ((uintptr_t)(g + i1) - 1u) >> 14;\n"
                "          if (p0_ != last_pg_ || p1_ != last_pg_) { dm_guest_write_prepare(g + i0, (size_t)(i1 - i0) * 4); last_pg_ = p1_; }\n"
                "          for (uint64_t mm = m; mm; mm &= mm - 1) { int j = __builtin_ctzll(mm); g[64 * blk + j] = a[j]; changed++; }\n"
                "          if (p) {\n"
                "              for (uint64_t mm = m; mm; mm &= mm - 1) { int j = __builtin_ctzll(mm); uint64_t off = w->addr + 4 * (64 * blk + j) - p->base;\n"
                "                  if (off / PAGE != cpg) { cpg = off / PAGE; sp = shadow_page(p, cpg); }\n"
                "                  if (sp) sp[(off % PAGE) / 4] = a[j]; }\n"
                "          }\n"
                "      }\n"
                "      ReleaseSRWLockShared(&g_lk);\n"
                "    }",
                1,
            )
            # 5b) Golden Rule 2.2: PS5 Zero-Copy UMA (VK_EXT_external_memory_host) for committed NVN pools <= 32 MiB
            text = text.replace(
                '#include "vk_mem.h"',
                '#include "vk_mem.h"\n'
                '#include "orbitals_plat_ps5.h"\n'
                'extern int g_ps5_ext_mem_host;\n'
                'extern PFN_vkGetMemoryHostPointerPropertiesEXT g_ps5_vkGetMemHostProps;\n'
                'extern VkDeviceSize g_ps5_host_mem_align;\n'
                'static _Atomic uint64_t s_uma_pools, s_uma_bytes;\n',
                1,
            )
            uma_field_anchor = "    uint32_t nvn_flags;           // the game's NVNmemoryPoolFlags (vkm_pool_flags): CPU_NO_ACCESS = the CPU never reads or writes it\n} pool_t_;"
            assert uma_field_anchor in text, "vk_mem.c pool_t_ nvn_flags anchor missing"
            text = text.replace(
                uma_field_anchor,
                "    uint32_t nvn_flags;           // the game's NVNmemoryPoolFlags (vkm_pool_flags): CPU_NO_ACCESS = the CPU never reads or writes it\n"
                "    int uma; VkDeviceMemory uma_mem;\n"
                "} pool_t_;",
                1,
            )
            uma_free_anchor = (
                "    if (p->sparse) { for (uint64_t g = 0; g < p->ngran; g++) vk_free_mem(&p->gran[g]); free(p->gran); }\n"
                "    else for (int k = 0; k < p->nwin; k++) vk_free_mem(&p->mem[k]);"
            )
            assert uma_free_anchor in text, "vk_mem.c pool_free anchor missing"
            text = text.replace(
                uma_free_anchor,
                "    if (p->uma) { if (p->uma_mem) { vkFreeMemory(g_vk.dev, p->uma_mem, NULL); atomic_fetch_sub(&s_uma_pools, 1); atomic_fetch_sub(&s_uma_bytes, p->size); } }\n"
                "    else if (p->sparse) { for (uint64_t g = 0; g < p->ngran; g++) vk_free_mem(&p->gran[g]); free(p->gran); }\n"
                "    else for (int k = 0; k < p->nwin; k++) vk_free_mem(&p->mem[k]);",
                1,
            )
            uma_helper = (
                "static int ps5_uma_on(void) {\n"
                "    static int v = -1;\n"
                "    if (v < 0) {\n"
                "        const char *e = getenv(\"NXRT_VK_UMA_ZERO_COPY\");\n"
                "        v = (g_ps5_ext_mem_host && g_ps5_vkGetMemHostProps && (!e || *e != '0')) ? 1 : 0;\n"
                "    }\n"
                "    return v;\n"
                "}\n"
                "static int ps5_try_import_uma_pool(pool_t_ *p) {\n"
                "    static _Atomic int ok_log, fail_log;\n"
                "    if (!ps5_uma_on() || !p || !p->up || !p->hot || !p->committed) return 0;\n"
                "    if (p->size == 0 || p->size > (32u << 20) || (g_max_buffer && p->size > g_max_buffer)) return 0;\n"
                "    uint64_t align = (g_ps5_host_mem_align > PAGE) ? (uint64_t)g_ps5_host_mem_align : (uint64_t)PAGE;\n"
                "    if ((p->base % align) != 0 || (p->size % align) != 0) return 0;\n"
                "    if (!orbitals_vm_is_committed_range((uint64_t)p->base, p->size)) return 0;\n"
                "    if (!orbitals_vm_back_range((uint64_t)p->base, p->size, 0)) return 0;\n"
                "    VkExternalMemoryBufferCreateInfo embci = {VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO, NULL, VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT};\n"
                "    VkBufferCreateInfo bci = {VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, &embci, 0, p->size, g_usage, VK_SHARING_MODE_EXCLUSIVE, 0, NULL};\n"
                "    VkBuffer b = VK_NULL_HANDLE;\n"
                "    VkResult r = vkCreateBuffer(g_vk.dev, &bci, NULL, &b);\n"
                "    if (r != VK_SUCCESS) {\n"
                "        if (atomic_fetch_add(&fail_log, 1) < 8) VKLOG(\"PS5 UMA import: vkCreateBuffer failed (%d) for %p+%#llx\", r, p->key, (unsigned long long)p->size);\n"
                "        return 0;\n"
                "    }\n"
                "    VkMemoryRequirements mr; vkGetBufferMemoryRequirements(g_vk.dev, b, &mr);\n"
                "    VkMemoryHostPointerPropertiesEXT hpp = {VK_STRUCTURE_TYPE_MEMORY_HOST_POINTER_PROPERTIES_EXT, NULL, 0};\n"
                "    r = g_ps5_vkGetMemHostProps(g_vk.dev, VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT, (void *)p->base, &hpp);\n"
                "    uint32_t bits = (r == VK_SUCCESS) ? (mr.memoryTypeBits & hpp.memoryTypeBits) : 0u;\n"
                "    if (r != VK_SUCCESS || !bits || mr.size > p->size) {\n"
                "        if (atomic_fetch_add(&fail_log, 1) < 8) VKLOG(\"PS5 UMA import: hostProps r=%d mrBits=%#x hostBits=%#x mrSize=%#llx pSize=%#llx for %p\", r, mr.memoryTypeBits, hpp.memoryTypeBits, (unsigned long long)mr.size, (unsigned long long)p->size, p->key);\n"
                "        vkDestroyBuffer(g_vk.dev, b, NULL);\n"
                "        return 0;\n"
                "    }\n"
                "    int mt = vk_mem_type(bits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, 0);\n"
                "    if (mt < 0) mt = vk_mem_type(bits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, 0);\n"
                "    if (mt < 0) mt = vk_mem_type(bits, 0, 0);\n"
                "    if (mt < 0) { vkDestroyBuffer(g_vk.dev, b, NULL); return 0; }\n"
                "    VkMemoryAllocateFlagsInfo afi = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_FLAGS_INFO, NULL, VK_MEMORY_ALLOCATE_DEVICE_ADDRESS_BIT, 0};\n"
                "    VkImportMemoryHostPointerInfoEXT impi = {VK_STRUCTURE_TYPE_IMPORT_MEMORY_HOST_POINTER_INFO_EXT, g_vk.f12.bufferDeviceAddress ? &afi : NULL, VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT, (void *)p->base};\n"
                "    VkMemoryAllocateInfo mai = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &impi, p->size, (uint32_t)mt};\n"
                "    VkDeviceMemory mem = VK_NULL_HANDLE;\n"
                "    r = vkAllocateMemory(g_vk.dev, &mai, NULL, &mem);\n"
                "    if (r != VK_SUCCESS) {\n"
                "        if (atomic_fetch_add(&fail_log, 1) < 8) VKLOG(\"PS5 UMA import: vkAllocateMemory failed (%d) mt=%d flags=%#x for %p+%#llx\", r, mt, g_vk.memp.memoryTypes[mt].propertyFlags, p->key, (unsigned long long)p->size);\n"
                "        vkDestroyBuffer(g_vk.dev, b, NULL);\n"
                "        return 0;\n"
                "    }\n"
                "    r = vkBindBufferMemory(g_vk.dev, b, mem, 0);\n"
                "    if (r != VK_SUCCESS) {\n"
                "        if (atomic_fetch_add(&fail_log, 1) < 8) VKLOG(\"PS5 UMA import: vkBindBufferMemory failed (%d) for %p+%#llx\", r, p->key, (unsigned long long)p->size);\n"
                "        vkFreeMemory(g_vk.dev, mem, NULL); vkDestroyBuffer(g_vk.dev, b, NULL);\n"
                "        return 0;\n"
                "    }\n"
                "    vk_name((uint64_t)b, VK_OBJECT_TYPE_BUFFER, \"nvn uma pool\");\n"
                "    p->buf[0] = b; p->win_lo[0] = 0; p->win_n[0] = p->size; p->nwin = 1;\n"
                "    p->sparse = 0; p->uma = 1; p->uma_mem = mem; p->bound = p->size;\n"
                "    atomic_fetch_add(&s_uma_pools, 1); atomic_fetch_add(&s_uma_bytes, p->size);\n"
                "    if (atomic_fetch_add(&ok_log, 1) < 8) VKLOG(\"PS5 UMA zero-copy pool imported: %p+%#llx mt=%d flags=%#x\", p->key, (unsigned long long)p->size, mt, g_vk.memp.memoryTypes[mt].propertyFlags);\n"
                "    return 1;\n"
                "}\n"
            )
            add_anchor = "void vkm_pool_add(const void *mem, uint64_t size) {"
            assert add_anchor in text, "vk_mem.c vkm_pool_add anchor missing"
            text = text.replace(add_anchor, uma_helper + "\n" + add_anchor, 1)
            sparse_anchor = "    p->sparse = g_vk.has.sparse_buffer && p->size >= (8u << 20);"
            assert sparse_anchor in text, "vk_mem.c p->sparse anchor missing"
            text = text.replace(
                sparse_anchor,
                "    if (ps5_try_import_uma_pool(p)) goto ps5_uma_register_;\n" + sparse_anchor,
                1,
            )
            reg_anchor = "    AcquireSRWLockExclusive(&g_lk);\n    if (g_npool < MAXPOOL)"
            assert reg_anchor in text, "vk_mem.c g_npool register anchor missing"
            text = text.replace(reg_anchor, "ps5_uma_register_:\n" + reg_anchor, 1)
            bind_anchor = "static int pool_bind(pool_t_ *p, uint64_t o, uint64_t n) {"
            assert bind_anchor in text, "vk_mem.c pool_bind anchor missing"
            text = text.replace(bind_anchor, bind_anchor + "\n    if (p->uma) return 0;", 1)
            needs_anchor = "static inline int page_needs(pool_t_ *p, uint64_t pg) {"
            assert needs_anchor in text, "vk_mem.c page_needs anchor missing"
            text = text.replace(needs_anchor, needs_anchor + "\n    if (p->uma) return 0;", 1)
            sync_anchor = "static uint64_t pool_sync(pool_t_ *p, uint64_t p0, uint64_t p1, VkCommandBuffer cb, uint64_t budget, uint64_t *stop_at) {"
            assert sync_anchor in text, "vk_mem.c pool_sync anchor missing"
            text = text.replace(sync_anchor, sync_anchor + "\n    if (p->uma) { if (stop_at) *stop_at = p1; return 0; }", 1)
            wbskip_anchor = (
                "static int wb_skip(uint64_t addr, uint64_t len, int count) {   // 1: a GPU write into a CPU_NO_ACCESS pool, which the CPU never reads: no copy back\n"
                "    AcquireSRWLockShared(&g_lk); pool_t_ *p = pool_find((uintptr_t)addr, len ? len : 1); int noacc = p && (p->nvn_flags & 1); ReleaseSRWLockShared(&g_lk);\n"
                "    if (!noacc) return 0;"
            )
            assert wbskip_anchor in text, "vk_mem.c wb_skip anchor missing"
            text = text.replace(
                wbskip_anchor,
                "static int wb_skip(uint64_t addr, uint64_t len, int count) {\n"
                "    AcquireSRWLockShared(&g_lk); pool_t_ *p = pool_find((uintptr_t)addr, len ? len : 1); int uma = p && p->uma; int noacc = p && (p->nvn_flags & 1); ReleaseSRWLockShared(&g_lk);\n"
                "    if (uma) return 2;\n"
                "    if (!noacc) return 0;",
                1,
            )
            gw_anchor = "    if (wb_skip(addr, len, 1)) return;"
            assert gw_anchor in text, "vk_mem.c gpu_wrote wb_skip anchor missing"
            text = text.replace(
                gw_anchor,
                "    { int wsk_ = wb_skip(addr, len, 1); if (wsk_) { if (wsk_ == 2 && !batched) { VkCommandBuffer cb_ = vks_cb(); if (cb_) wb_to_host(cb_); } return; } }",
                1,
            )
            cpualso_anchor = "void vkm_cpu_also(uint64_t addr, uint64_t len, const void *data, int fill, uint32_t value) {"
            assert cpualso_anchor in text, "vk_mem.c vkm_cpu_also anchor missing"
            text = text.replace(
                cpualso_anchor,
                cpualso_anchor + "\n"
                "    { AcquireSRWLockShared(&g_lk); pool_t_ *up_ = pool_find((uintptr_t)addr, len ? len : 1); int is_uma_ = up_ && up_->uma; ReleaseSRWLockShared(&g_lk); if (is_uma_) return; }",
                1,
            )
            tick_anchor = '    if (wb_gpu()) { static uint64_t p0, p1, p2, p3;'
            assert tick_anchor in text, "vk_mem.c vkm_frame_tick anchor missing"
            text = text.replace(
                tick_anchor,
                '    if (ps5_uma_on()) VKLOG("PS5 UMA zero-copy active: %llu pools (%.1f MB)", (unsigned long long)atomic_load(&s_uma_pools), atomic_load(&s_uma_bytes) / 1048576.0);\n' + tick_anchor,
                1,
            )
            # 5c) UMA O(1) fast-path in vkm_use_(), vkm_sync_all(), and skip redundant full-pipeline barriers in vkm_gpu_writebacks()
            use_fast_anchor = (
                "    if (recording && g_use_fast && g_seen_on && g_seen[h].addr == addr && g_seen[h].len == len && g_seen[h].pgen == pgen && g_seen[h].buf) {\n"
                "        uint64_t now = nvn_dirty_now(); uint32_t ep = atomic_load(&g_sub_epoch);"
            )
            assert use_fast_anchor in text, "vk_mem.c vkm_use_ fast anchor missing"
            text = text.replace(
                use_fast_anchor,
                "    if (recording && g_use_fast && g_seen_on && g_seen[h].addr == addr && g_seen[h].len == len && g_seen[h].pgen == pgen && g_seen[h].buf) {\n"
                "        if (g_seen[h].pool && g_seen[h].pool->uma) { s_use_hit++; if (buf) *buf = g_seen[h].buf; if (off) *off = g_seen[h].off; return 1; }\n"
                "        uint64_t now = nvn_dirty_now(); uint32_t ep = atomic_load(&g_sub_epoch);",
                1,
            )
            syncall_anchor = "        pool_t_ *p = g_pool[i];\n        uint64_t from = p->cursor < p->npages ? p->cursor : 0"
            assert syncall_anchor in text, "vk_mem.c vkm_sync_all anchor missing"
            text = text.replace(
                syncall_anchor,
                "        pool_t_ *p = g_pool[i];\n        if (p->uma) { g_rr = (i + 1) % g_npool; continue; }\n        uint64_t from = p->cursor < p->npages ? p->cursor : 0",
                1,
            )
            wbs_anchor = (
                "    vk_mem_barrier(cb, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_WRITE_BIT,\n"
                "                   VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT);\n"
                "    for (int i = 0; i < count; i++) {\n"
                "        if (ranges[i].land) gpu_wrote_base(&ranges[i], cb);\n"
                "        else gpu_wrote(ranges[i].a, ranges[i].n, 1);\n"
                "    }\n"
                "    wb_to_host(cb);"
            )
            assert wbs_anchor in text, "vk_mem.c vkm_gpu_writebacks anchor missing"
            text = text.replace(
                wbs_anchor,
                "    { int need_copy_ = 0;\n"
                "      for (int i = 0; i < count; i++) {\n"
                "          if (ranges[i].land || !wb_skip(ranges[i].a, ranges[i].n, 0)) { need_copy_ = 1; break; }\n"
                "      }\n"
                "      if (need_copy_) {\n"
                "          vk_mem_barrier(cb, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_WRITE_BIT,\n"
                "                         VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT);\n"
                "          for (int i = 0; i < count; i++) {\n"
                "              if (ranges[i].land) gpu_wrote_base(&ranges[i], cb);\n"
                "              else gpu_wrote(ranges[i].a, ranges[i].n, 1);\n"
                "          }\n"
                "      }\n"
                "      wb_to_host(cb);\n"
                "    }",
                1,
            )
            # 6) Use real pthread_rwlock_t for vk_mem.c:g_lk (never paired with a CV) so readers never block each other
            glk_anchor = "static SRWLOCK g_lk = SRWLOCK_INIT;"
            assert glk_anchor in text, "vk_mem.c g_lk anchor missing"
            text = text.replace(glk_anchor, "static pthread_rwlock_t g_lk = PTHREAD_RWLOCK_INITIALIZER;", 1)
            text = text.replace("AcquireSRWLockShared(&g_lk)", "pthread_rwlock_rdlock(&g_lk)")
            text = text.replace("ReleaseSRWLockShared(&g_lk)", "pthread_rwlock_unlock(&g_lk)")
            text = text.replace("AcquireSRWLockExclusive(&g_lk)", "pthread_rwlock_wrlock(&g_lk)")
            text = text.replace("ReleaseSRWLockExclusive(&g_lk)", "pthread_rwlock_unlock(&g_lk)")
    elif name == "vk_tex.c":
        # Use real pthread_rwlock_t for vk_tex.c:g_lk (never paired with a CV) so readers never block each other
        tex_glk_anchor = "static SRWLOCK g_lk = SRWLOCK_INIT;"
        assert tex_glk_anchor in text, "vk_tex.c g_lk anchor missing"
        text = text.replace(tex_glk_anchor, "static pthread_rwlock_t g_lk = PTHREAD_RWLOCK_INITIALIZER;", 1)
        text = text.replace("AcquireSRWLockShared(&g_lk)", "pthread_rwlock_rdlock(&g_lk)")
        text = text.replace("ReleaseSRWLockShared(&g_lk)", "pthread_rwlock_unlock(&g_lk)")
        text = text.replace("AcquireSRWLockExclusive(&g_lk)", "pthread_rwlock_wrlock(&g_lk)")
        text = text.replace("ReleaseSRWLockExclusive(&g_lk)", "pthread_rwlock_unlock(&g_lk)")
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
    elif name == "vk_replay.c":
        # Feed live GPU frame ms into the Orbitals PS5 HUD telemetry
        text = '#include "orbitals_hud_ps5.h"\n' + text
        text = text.replace(
            'if (gs > pgs) VKLOG("GPU time up to frame %llu: %.2f ms per frame (%.2f ms per submission, %.1f submissions per frame; timestamps around each submission\'s replay)",\n'
            '                        (unsigned long long)frame, (gn - pgn) / 1e6 / (double)(frame - pf), (gn - pgn) / 1e6 / (double)(gs - pgs), (double)(gs - pgs) / (double)(frame - pf));',
            'if (gs > pgs) { double gm_ = (gn - pgn) / 1e6 / (double)(frame - pf); orbitals_hud_note_gpu_ms((float)gm_);\n'
            '        VKLOG("GPU time up to frame %llu: %.2f ms per frame (%.2f ms per submission, %.1f submissions per frame; timestamps around each submission\'s replay)",\n'
            '                        (unsigned long long)frame, gm_, (gn - pgn) / 1e6 / (double)(gs - pgs), (double)(gs - pgs) / (double)(frame - pf)); }',
            1,
        )
        # Lock-free sampler cmp/nocmp memoization in g_smemo + only hash/scan mismatch dedupe when why != NULL
        smemo_anchor = (
            "static tex_memo_e g_tmemo[8192]; static struct { uint32_t key; uint32_t sub; LONG gen; VkSampler s; } g_smemo[2048]; static uint32_t g_memo_sub = 1;\n"
            "static int memo_on(void) { static int v = -1; if (v < 0) v = vkc_int(\"tex_memo\", 1); return v; }\n"
            "static VkImageView tex_view_m(int tid, const vks_bind *b, VkImageLayout *layout, vkt_image **out_im) {\n"
            "    if (!memo_on() || tid <= 0) return tex_view(tid, b, layout, out_im);\n"
            "    uint64_t key = (uint64_t)(uint32_t)tid | (uint64_t)(b->vtype & 0xff) << 32 | (uint64_t)(b->ms & 1) << 40 | (uint64_t)(b->depth & 1) << 41 | (uint64_t)(b->ct & 0xff) << 42;\n"
            "    LONG gen = g_vkt_reg_gen; uint64_t h = key * 0x9E3779B97F4A7C15ull; tex_memo_e *e = &g_tmemo[h >> 51];\n"
            "    if (e->key == key && e->sub == g_memo_sub && e->gen == gen) { *layout = e->layout; *out_im = e->im; return e->view; }\n"
            "    VkImageView v = tex_view(tid, b, layout, out_im);\n"
            "    if (g_vkt_reg_gen == gen) { e->key = key; e->sub = g_memo_sub; e->gen = gen; e->view = v; e->layout = *layout; e->im = *out_im; }\n"
            "    return v;\n"
            "}\n"
            "static VkSampler samp_get_m(int sid) {\n"
            "    if (!memo_on() || sid <= 0) return samp_get(sid);\n"
            "    LONG gen = g_vkt_reg_gen; uint32_t i = ((uint32_t)sid * 2654435761u) >> 21;\n"
            "    if (g_smemo[i].key == (uint32_t)sid && g_smemo[i].sub == g_memo_sub && g_smemo[i].gen == gen) return g_smemo[i].s;\n"
            "    VkSampler s = samp_get(sid);\n"
            "    if (g_vkt_reg_gen == gen) { g_smemo[i].key = (uint32_t)sid; g_smemo[i].sub = g_memo_sub; g_smemo[i].gen = gen; g_smemo[i].s = s; }\n"
            "    return s;\n"
            "}"
        )
        assert smemo_anchor in text, "vk_replay.c smemo anchor missing"
        text = text.replace(
            smemo_anchor,
            "static tex_memo_e g_tmemo[8192]; static struct { uint32_t key; uint32_t sub; LONG gen; VkSampler s; VkSampler nocmp_s; uint8_t cmp; } g_smemo[2048]; static uint32_t g_memo_sub = 1;\n"
            "static int memo_on(void) { static int v = -1; if (v < 0) v = vkc_int(\"tex_memo\", 1); return v; }\n"
            "static VkImageView tex_view_m(int tid, const vks_bind *b, VkImageLayout *layout, vkt_image **out_im) {\n"
            "    if (!memo_on() || tid <= 0) return tex_view(tid, b, layout, out_im);\n"
            "    uint64_t key = (uint64_t)(uint32_t)tid | (uint64_t)(b->vtype & 0xff) << 32 | (uint64_t)(b->ms & 1) << 40 | (uint64_t)(b->depth & 1) << 41 | (uint64_t)(b->ct & 0xff) << 42;\n"
            "    LONG gen = g_vkt_reg_gen; uint64_t h = key * 0x9E3779B97F4A7C15ull; tex_memo_e *e = &g_tmemo[h >> 51];\n"
            "    if (e->key == key && e->sub == g_memo_sub && e->gen == gen) { *layout = e->layout; *out_im = e->im; return e->view; }\n"
            "    VkImageView v = tex_view(tid, b, layout, out_im);\n"
            "    if (g_vkt_reg_gen == gen) { e->key = key; e->sub = g_memo_sub; e->gen = gen; e->view = v; e->layout = *layout; e->im = *out_im; }\n"
            "    return v;\n"
            "}\n"
            "static VkSampler samp_get_m_info(int sid, int *out_cmp, VkSampler *out_nocmp) {\n"
            "    if (sid <= 0) { *out_cmp = 0; *out_nocmp = VK_NULL_HANDLE; return R0.samp; }\n"
            "    int use_m = memo_on();\n"
            "    LONG gen = g_vkt_reg_gen; uint32_t i = ((uint32_t)sid * 2654435761u) >> 21;\n"
            "    if (use_m && g_smemo[i].key == (uint32_t)sid && g_smemo[i].sub == g_memo_sub && g_smemo[i].gen == gen) {\n"
            "        *out_cmp = g_smemo[i].cmp; *out_nocmp = g_smemo[i].nocmp_s; return g_smemo[i].s;\n"
            "    }\n"
            "    samp_par p; VkSampler s = R0.samp; int cmp = 0; VkSampler nocmp_s = VK_NULL_HANDLE;\n"
            "    if (vkt_samp_copy(sid, &p)) {\n"
            "        VkSampler vs_ = vkt_sampler(&p); if (vs_) s = vs_;\n"
            "        cmp = p.cmp_mode == NVN_COMPARE_MODE_COMPARE_R_TO_TEXTURE;\n"
            "        if (cmp) { samp_par q = p; q.cmp_mode = NVN_COMPARE_MODE_NONE; nocmp_s = vkt_sampler(&q); }\n"
            "    }\n"
            "    if (use_m && g_vkt_reg_gen == gen) {\n"
            "        g_smemo[i].key = (uint32_t)sid; g_smemo[i].sub = g_memo_sub; g_smemo[i].gen = gen;\n"
            "        g_smemo[i].s = s; g_smemo[i].nocmp_s = nocmp_s; g_smemo[i].cmp = (uint8_t)cmp;\n"
            "    }\n"
            "    *out_cmp = cmp; *out_nocmp = nocmp_s; return s;\n"
            "}\n"
            "static VkSampler samp_get_m(int sid) {\n"
            "    int c_; VkSampler nc_; return samp_get_m_info(sid, &c_, &nc_);\n"
            "}",
            1,
        )
        ws_tex_anchor = (
            "                o->sampler = samp_get_m(sid);\n"
            "                PD(\"  %s st%d b%u %s tid=%d sid=%d ser%llu %s %ux%u\", sh->key, st, b->binding,\n"
            "                   b->kind == VKB_TEX_UBO ? \"tex_ubo\" : \"tex\", tid, sid,\n"
            "                   im ? (unsigned long long)im->serial : 0ull, im ? im->fi->name : \"unresolved\",\n"
            "                   im ? im->w : 0, im ? im->h : 0);\n"
            "                { static int vsnt = -1; if (vsnt < 0) { const char *e = getenv(\"NXRT_VK_VS_NOTEX\"); vsnt = e && *e == '1'; }   // test switch: vertex shaders sample null textures (zeros)\n"
            "                  if (vsnt && st == 0) { o->imageView = VK_NULL_HANDLE; im = NULL; } }\n"
            "                if (note) vsnote(\"t%u id%d %s%ux%u \", b->binding, tid, im ? \"\" : \"null \", im ? im->w : 0, im ? im->h : 0);\n"
            "                if (!o->imageView) o->imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;\n"
            "                if ((b->dref || b->plain) && o->imageView) {   // the shader's depth comparison against what is bound: Vulkan leaves a mismatch undefined\n"
            "                    samp_par sp_; int cmp = sid > 0 && vkt_samp_copy(sid, &sp_) && sp_.cmp_mode == NVN_COMPARE_MODE_COMPARE_R_TO_TEXTURE;\n"
            "                    int dview = im ? (im->aspect & VK_IMAGE_ASPECT_DEPTH_BIT) != 0 : 1;   // no image: the depth-compare view of dcmp_view\n"
            "                    const char *why = b->dref && !dview ? \"a depth comparison on a colour image\" : b->dref && !cmp ? \"a depth comparison with a sampler that does not compare\" :\n"
            "                                      b->plain && cmp ? \"a sample without comparison through a comparing sampler\" : NULL;\n"
            "                    // The console's sampler compares only when the instruction asks for it (TEX.DC): a plain sample through a comparing sampler reads the depth itself.\n"
            "                    // In Vulkan a comparing sampler under a plain OpImageSample is undefined; on NVIDIA it is the suspect of the GPU freeze (docs/PLAN_NEXT.md 5b).\n"
            "                    // Such a binding gets the same sampler without comparison. gamectl set plain_nocmp 0 (NXRT_VK_PLAIN_NOCMP=0): the comparing sampler, as before\n"
            "                    int nocmp = 0;\n"
            "                    if (b->plain && !b->dref && cmp && vkc_int(\"plain_nocmp\", 1)) { samp_par q = sp_; q.cmp_mode = NVN_COMPARE_MODE_NONE; VkSampler s2 = vkt_sampler(&q); if (s2) { o->sampler = s2; nocmp = 1; g_st.plain_nocmp++; } }\n"
            "                    static uint64_t seen[512]; static int nseen; uint64_t sk = 1469598103934665603ull;   // once per shader, binding and kind\n"
            "                    for (const char *c = sh->key; *c; c++) sk = (sk ^ (uint8_t)*c) * 1099511628211ull;\n"
            "                    sk = (sk ^ b->binding) * 1099511628211ull; sk = (sk ^ (uintptr_t)why) * 1099511628211ull;\n"
            "                    int fresh = why != NULL; for (int k = 0; fresh && k < nseen; k++) if (seen[k] == sk) fresh = 0;\n"
            "                    if (fresh && nseen < 512) seen[nseen++] = sk; else fresh = 0;\n"
            "                    if (fresh) {\n"
            "                        VKLOG(\"descriptor mismatch: shader %s binding %u (%s%s): %s; texture ID %d ser%llu %s %ux%u, sampler ID %d%s\", sh->key, b->binding, b->dref ? \"compare\" : \"\", b->dref && b->plain ? \" and plain\" : b->plain ? \"plain\" : \"\",\n"
            "                              why, tid, im ? (unsigned long long)im->serial : 0ull, im ? im->fi->name : \"(depth view)\", im ? im->w : 0, im ? im->h : 0, sid, nocmp ? \" (bound without comparison)\" : \"\"); }\n"
            "                }"
        )
        assert ws_tex_anchor in text, "vk_replay.c write_set_ texture anchor missing"
        text = text.replace(
            ws_tex_anchor,
            "                int cmp_ = 0; VkSampler nocmp_s_ = VK_NULL_HANDLE;\n"
            "                o->sampler = samp_get_m_info(sid, &cmp_, &nocmp_s_);\n"
            "                PD(\"  %s st%d b%u %s tid=%d sid=%d ser%llu %s %ux%u\", sh->key, st, b->binding,\n"
            "                   b->kind == VKB_TEX_UBO ? \"tex_ubo\" : \"tex\", tid, sid,\n"
            "                   im ? (unsigned long long)im->serial : 0ull, im ? im->fi->name : \"unresolved\",\n"
            "                   im ? im->w : 0, im ? im->h : 0);\n"
            "                { static int vsnt = -1; if (vsnt < 0) { const char *e = getenv(\"NXRT_VK_VS_NOTEX\"); vsnt = e && *e == '1'; }   // test switch: vertex shaders sample null textures (zeros)\n"
            "                  if (vsnt && st == 0) { o->imageView = VK_NULL_HANDLE; im = NULL; } }\n"
            "                if (note) vsnote(\"t%u id%d %s%ux%u \", b->binding, tid, im ? \"\" : \"null \", im ? im->w : 0, im ? im->h : 0);\n"
            "                if (!o->imageView) o->imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;\n"
            "                if ((b->dref || b->plain) && o->imageView) {   // the shader's depth comparison against what is bound: Vulkan leaves a mismatch undefined\n"
            "                    int dview = im ? (im->aspect & VK_IMAGE_ASPECT_DEPTH_BIT) != 0 : 1;   // no image: the depth-compare view of dcmp_view\n"
            "                    const char *why = b->dref && !dview ? \"a depth comparison on a colour image\" : b->dref && !cmp_ ? \"a depth comparison with a sampler that does not compare\" :\n"
            "                                      b->plain && cmp_ ? \"a sample without comparison through a comparing sampler\" : NULL;\n"
            "                    if (why) {\n"
            "                        int nocmp = 0;\n"
            "                        if (b->plain && !b->dref && cmp_ && vkc_int(\"plain_nocmp\", 1) && nocmp_s_) { o->sampler = nocmp_s_; nocmp = 1; g_st.plain_nocmp++; }\n"
            "                        static uint64_t seen[512]; static int nseen; uint64_t sk = 1469598103934665603ull;\n"
            "                        for (const char *c = sh->key; *c; c++) sk = (sk ^ (uint8_t)*c) * 1099511628211ull;\n"
            "                        sk = (sk ^ b->binding) * 1099511628211ull; sk = (sk ^ (uintptr_t)why) * 1099511628211ull;\n"
            "                        int fresh = 1; for (int k = 0; k < nseen; k++) if (seen[k] == sk) { fresh = 0; break; }\n"
            "                        if (fresh && nseen < 512) {\n"
            "                            seen[nseen++] = sk;\n"
            "                            VKLOG(\"descriptor mismatch: shader %s binding %u (%s%s): %s; texture ID %d ser%llu %s %ux%u, sampler ID %d%s\", sh->key, b->binding, b->dref ? \"compare\" : \"\", b->dref && b->plain ? \" and plain\" : b->plain ? \"plain\" : \"\",\n"
            "                                  why, tid, im ? (unsigned long long)im->serial : 0ull, im ? im->fi->name : \"(depth view)\", im ? im->w : 0, im ? im->h : 0, sid, nocmp ? \" (bound without comparison)\" : \"\");\n"
            "                        }\n"
            "                    }\n"
            "                }",
            1,
        )
    elif name == "vk_present.c":
        # Wire custom Orbitals retro-anime L3+R3 HUD & Control Deck + native Vulkan 2x Optical-Flow FrameGen
        text = text.replace(
            '#include "present_frag.h"',
            '#include "present_frag.h"\n#include "orbitals_hud_frag.h"\n#include "orbitals_hud_ps5.h"\n#include "orbitals_fg_ps5.h"',
            1,
        )
        text = text.replace(
            "enum { PQ = 4, NFR = 3, TRING = 256, STAT_N = 300 };",
            "enum { PQ = 4, NFR = 4, TRING = 256, STAT_N = 300 };",
            1,
        )
        text = text.replace(
            "uint32_t nimg = caps.minImageCount < 3 ? 3 : caps.minImageCount;",
            "uint32_t nimg = caps.minImageCount < 4 ? 4 : caps.minImageCount;",
            1,
        )
        text = text.replace(
            "    int stretch_wide;\n} g_p;",
            "    int stretch_wide;\n"
            "    /* PS5 Orbitals L3+R3 HUD overlay + deferred FrameGen 2nd present */\n"
            "    VkPipeline hud_pipe; VkFormat hud_pipe_fmt;\n"
            "    VkImage hud_img; VkImageView hud_view; vk_alloc hud_mem;\n"
            "    VkBuffer hud_stage; vk_alloc hud_stage_mem;\n"
            "    VkDescriptorSet hud_ds; VkDescriptorSet dummy_ds; int hud_ready; uint64_t hud_prev_ns;\n"
            "    VkDescriptorSet fg_pend_ds; int fg_pend_hud; uint64_t fg_last_p1_ns;\n"
            "} g_p;",
            1,
        )
        hud_helpers = """
static int make_hud_pipeline(VkFormat fmt) {
    if (g_p.hud_pipe && g_p.hud_pipe_fmt == fmt) return 0;
    if (g_p.hud_pipe) { vkDestroyPipeline(g_vk.dev, g_p.hud_pipe, NULL); g_p.hud_pipe = VK_NULL_HANDLE; }
    VkShaderModule vs = shader(present_vert_spv, sizeof present_vert_spv);
    VkShaderModule fs = shader(orbitals_hud_frag_spv, sizeof orbitals_hud_frag_spv);
    VkPipelineShaderStageCreateInfo st[2] = {
        {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, NULL, 0, VK_SHADER_STAGE_VERTEX_BIT, vs, "main", NULL},
        {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, NULL, 0, VK_SHADER_STAGE_FRAGMENT_BIT, fs, "main", NULL}};
    VkPipelineVertexInputStateCreateInfo vi = {VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
    VkPipelineInputAssemblyStateCreateInfo ia = {VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO, NULL, 0, VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST, VK_FALSE};
    VkPipelineViewportStateCreateInfo vp = {VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO, NULL, 0, 1, NULL, 1, NULL};
    VkPipelineRasterizationStateCreateInfo rs = {VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO, NULL, 0, VK_FALSE, VK_FALSE, VK_POLYGON_MODE_FILL,
                                                 VK_CULL_MODE_NONE, VK_FRONT_FACE_COUNTER_CLOCKWISE, VK_FALSE, 0, 0, 0, 1.0f};
    VkPipelineMultisampleStateCreateInfo ms = {VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO, NULL, 0, VK_SAMPLE_COUNT_1_BIT};
    VkPipelineColorBlendAttachmentState ba = {
        VK_TRUE, VK_BLEND_FACTOR_SRC_ALPHA, VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA, VK_BLEND_OP_ADD,
        VK_BLEND_FACTOR_ONE, VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA, VK_BLEND_OP_ADD, 0xf};
    VkPipelineColorBlendStateCreateInfo cb = {VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO, NULL, 0, VK_FALSE, 0, 1, &ba};
    VkDynamicState dyn[2] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
    VkPipelineDynamicStateCreateInfo ds = {VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO, NULL, 0, 2, dyn};
    VkPipelineRenderingCreateInfo ri = {VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO, NULL, 0, 1, &fmt, VK_FORMAT_UNDEFINED, VK_FORMAT_UNDEFINED};
    VkGraphicsPipelineCreateInfo pci = {VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO, &ri, 0, 2, st, &vi, &ia, NULL, &vp, &rs, &ms, NULL, &cb, &ds, g_p.pl,
                                        VK_NULL_HANDLE, 0, VK_NULL_HANDLE, -1};
    VkResult r = vkCreateGraphicsPipelines(g_vk.dev, VK_NULL_HANDLE, 1, &pci, NULL, &g_p.hud_pipe);
    vkDestroyShaderModule(g_vk.dev, vs, NULL); vkDestroyShaderModule(g_vk.dev, fs, NULL);
    if (r != VK_SUCCESS) { VKRED("HUD pipeline create failed (%d)", r); return -1; }
    g_p.hud_pipe_fmt = fmt;
    return 0;
}

static int ensure_hud_resources(void) {
    if (g_p.hud_ready) return 1;
    size_t bytes = (size_t)ORBITALS_HUD_W * (size_t)ORBITALS_HUD_H * 4u;
    VkBufferCreateInfo bci = {VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, NULL, 0, bytes, VK_BUFFER_USAGE_TRANSFER_SRC_BIT, VK_SHARING_MODE_EXCLUSIVE, 0, NULL};
    if (vkCreateBuffer(g_vk.dev, &bci, NULL, &g_p.hud_stage) != VK_SUCCESS) { VKRED("HUD stage buffer failed"); return 0; }
    VkMemoryRequirements bmr; vkGetBufferMemoryRequirements(g_vk.dev, g_p.hud_stage, &bmr);
    if (vk_alloc_mem(&bmr, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, 0, &g_p.hud_stage_mem) || !g_p.hud_stage_mem.map) { VKRED("HUD stage mem failed"); return 0; }
    vkBindBufferMemory(g_vk.dev, g_p.hud_stage, g_p.hud_stage_mem.mem, g_p.hud_stage_mem.off);
    memset(g_p.hud_stage_mem.map, 0, bytes);

    VkImageCreateInfo ic = {VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, NULL, 0, VK_IMAGE_TYPE_2D, VK_FORMAT_R8G8B8A8_UNORM,
                            {ORBITALS_HUD_W, ORBITALS_HUD_H, 1}, 1, 1, VK_SAMPLE_COUNT_1_BIT, VK_IMAGE_TILING_OPTIMAL,
                            VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT, VK_SHARING_MODE_EXCLUSIVE, 0, NULL, VK_IMAGE_LAYOUT_UNDEFINED};
    if (vkCreateImage(g_vk.dev, &ic, NULL, &g_p.hud_img) != VK_SUCCESS) { VKRED("HUD image failed"); return 0; }
    VkMemoryRequirements imr; vkGetImageMemoryRequirements(g_vk.dev, g_p.hud_img, &imr);
    if (vk_alloc_mem(&imr, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, 0, &g_p.hud_mem)) { VKRED("HUD image mem failed"); return 0; }
    vkBindImageMemory(g_vk.dev, g_p.hud_img, g_p.hud_mem.mem, g_p.hud_mem.off);
    VkImageViewCreateInfo vci = {VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, NULL, 0, g_p.hud_img, VK_IMAGE_VIEW_TYPE_2D, VK_FORMAT_R8G8B8A8_UNORM, {0},
                                 {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    if (vkCreateImageView(g_vk.dev, &vci, NULL, &g_p.hud_view) != VK_SUCCESS) { VKRED("HUD view failed"); return 0; }
    VkDescriptorSetAllocateInfo da = {VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, NULL, g_p.dp, 1, &g_p.dsl};
    if (vkAllocateDescriptorSets(g_vk.dev, &da, &g_p.hud_ds) != VK_SUCCESS) { VKRED("HUD ds alloc failed"); return 0; }
    VkDescriptorImageInfo dii = {g_p.samp, g_p.hud_view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
    VkWriteDescriptorSet w = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_p.hud_ds, 0, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &dii, NULL, NULL};
    vkUpdateDescriptorSets(g_vk.dev, 1, &w, 0, NULL);
    g_p.hud_ready = 1;
    VKLOG("present: Orbitals L3+R3 HUD overlay initialized (%dx%d)", ORBITALS_HUD_W, ORBITALS_HUD_H);
    return 1;
}
"""
        text = text.replace(
            "static void destroy_swapchain_views(void) {",
            hud_helpers + "\nstatic void destroy_swapchain_views(void) {",
            1,
        )
        text = text.replace(
            "VkPipelineLayoutCreateInfo pl = {VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, NULL, 0, 1, &g_p.dsl, 1, &pcr};\n"
            "    vkCreatePipelineLayout(g_vk.dev, &pl, NULL, &g_p.pl);\n"
            "    VkDescriptorPoolSize ps = {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, NFR};\n"
            "    VkDescriptorPoolCreateInfo dp = {VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, NULL, 0, NFR, 1, &ps};",
            "VkDescriptorSetLayout dsls_[2] = {g_p.dsl, g_p.dsl};\n"
            "    VkPipelineLayoutCreateInfo pl = {VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, NULL, 0, 2, dsls_, 1, &pcr};\n"
            "    vkCreatePipelineLayout(g_vk.dev, &pl, NULL, &g_p.pl);\n"
            "    VkDescriptorPoolSize ps = {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, NFR + 2};\n"
            "    VkDescriptorPoolCreateInfo dp = {VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, NULL, 0, NFR + 2, 1, &ps};",
            1,
        )
        text = text.replace(
            "    if (vk_once_end(cb)) return -1;",
            "    if (vk_once_end(cb)) return -1;\n"
            "    { VkDescriptorSetAllocateInfo dda_ = {VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, NULL, g_p.dp, 1, &g_p.dsl};\n"
            "      vkAllocateDescriptorSets(g_vk.dev, &dda_, &g_p.dummy_ds);\n"
            "      VkDescriptorImageInfo ddi_ = {g_p.samp, g_p.dummy_view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};\n"
            "      VkWriteDescriptorSet dw_ = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_p.dummy_ds, 0, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &ddi_, NULL, NULL};\n"
            "      vkUpdateDescriptorSets(g_vk.dev, 1, &dw_, 0, NULL); }",
            1,
        )
        text = text.replace(
            "    vkBeginCommandBuffer(f->cb, &bi);",
            "    vkBeginCommandBuffer(f->cb, &bi);\n"
            "    { uint64_t hnow_ = now_ns(); if (g_p.hud_prev_ns) orbitals_hud_note_present((double)(hnow_ - g_p.hud_prev_ns) / 1e6, g_p.ext.width, g_p.ext.height); g_p.hud_prev_ns = hnow_; }\n"
            "    orbitals_hud_sync_present_state(&g_p.upscale, &g_p.sharpness);\n"
            "    int hud_on_ = orbitals_hud_is_visible() && ensure_hud_resources();\n"
            "    if (hud_on_ && orbitals_hud_render_rgba((uint8_t *)g_p.hud_stage_mem.map, now_ns())) {\n"
            "        static int hud_up_logged_ = 0;\n"
            "        if (!hud_up_logged_) { hud_up_logged_ = 1; uint32_t nz_ = 0; const uint8_t *hp_ = (const uint8_t *)g_p.hud_stage_mem.map; for (size_t hi_ = 3; hi_ < (size_t)ORBITALS_HUD_W * ORBITALS_HUD_H * 4u; hi_ += 4) if (hp_[hi_]) nz_++; VKLOG(\"present: HUD first upload nz_alpha=%u\", nz_); }\n"
            "        vk_mem_barrier(f->cb, VK_PIPELINE_STAGE_2_HOST_BIT, VK_ACCESS_2_HOST_WRITE_BIT, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_READ_BIT);\n"
            "        vk_image_barrier(f->cb, g_p.hud_img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,\n"
            "                         VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT);\n"
            "        VkBufferImageCopy hc_ = {0, 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {0, 0, 0}, {ORBITALS_HUD_W, ORBITALS_HUD_H, 1}};\n"
            "        vkCmdCopyBufferToImage(f->cb, g_p.hud_stage, g_p.hud_img, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &hc_);\n"
            "        vk_image_barrier(f->cb, g_p.hud_img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,\n"
            "                         VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);\n"
            "    }",
            1,
        )
        text = text.replace(
            "    vk_image_barrier(f->cb, img->image, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,\n"
            "                     VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, 0, VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT);\n"
            "    VkRenderingAttachmentInfo ca = {VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO, NULL, img->view, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, 0, VK_NULL_HANDLE,\n"
            "                                    VK_IMAGE_LAYOUT_UNDEFINED, VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_STORE_OP_STORE, {{{0, 0, 0, 1}}}};\n"
            "    VkRenderingInfo ri = {VK_STRUCTURE_TYPE_RENDERING_INFO, NULL, 0, {{0, 0}, g_p.ext}, 1, 0, 1, &ca, NULL, NULL};\n"
            "    vkCmdBeginRendering(f->cb, &ri);\n"
            "    vkCmdBindPipeline(f->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pipe);\n"
            "    vkCmdSetViewport(f->cb, 0, 1, &vp); vkCmdSetScissor(f->cb, 0, 1, &sc);\n"
            "    vkCmdBindDescriptorSets(f->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pl, 0, 1, &f->ds, 0, NULL);\n"
            "    float mode = !have ? 1.0f : s > 1.01f && !stretch ? (float)g_p.upscale : 0.0f;\n"
            "    if (mode == 3.0f && !g_p.upscale_logged) {\n"
            "        g_p.upscale_logged = 1;\n"
            "        VKLOG(\"present: FSR 1 EASU active, %.0fx%.0f -> %.0fx%.0f\", pw, ph, vw, vh);\n"
            "    }\n"
            "    float pc[12] = {u0, v0, u1, v1, mode, (float)(atomic_load(&g_p.count) + 1), pw, ph, g_p.sharpness, vw, vh, 0};\n"
            "    vkCmdPushConstants(f->cb, g_p.pl, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof pc, pc);\n"
            "    vkCmdDraw(f->cb, 3, 1, 0, 0);\n"
            "    vkCmdEndRendering(f->cb);",
            "    float mode = !have ? 1.0f : s > 1.01f && !stretch ? (float)g_p.upscale : 0.0f;\n"
            "    if (mode == 3.0f && !g_p.upscale_logged) {\n"
            "        g_p.upscale_logged = 1;\n"
            "        VKLOG(\"present: FSR 1 EASU active, %.0fx%.0f -> %.0fx%.0f\", pw, ph, vw, vh);\n"
            "    }\n"
            "    float pc[12] = {u0, v0, u1, v1, mode, (float)(atomic_load(&g_p.count) + 1), pw, ph, g_p.sharpness, vw, vh, 0};\n"
            "    VkDescriptorSet fg_mid_ds_ = VK_NULL_HANDLE, fg_curr_ds_ = VK_NULL_HANDLE;\n"
            "    uint64_t fg_now_ = now_ns();\n"
            "    uint64_t fg_dt_ = g_p.fg_last_p1_ns ? (fg_now_ - g_p.fg_last_p1_ns) : 33333333ull;\n"
            "    g_p.fg_last_p1_ns = fg_now_;\n"
            "    int fg_want_ = have && it->serial && orbitals_hud_framegen_enabled() && (fg_dt_ <= 75000000ull);\n"
            "    int fg_res_ = 0;\n"
            "    if (fg_want_ && orbitals_fg_ensure(g_p.ext.width, g_p.ext.height, g_p.pl, g_p.dsl, g_p.samp, present_vert_spv, sizeof present_vert_spv, present_frag_spv, sizeof present_frag_spv)) {\n"
            "        fg_res_ = orbitals_fg_record(f->cb, f->ds, &vp, &sc, pc, &fg_mid_ds_, &fg_curr_ds_);\n"
            "    } else if (!fg_want_) {\n"
            "        orbitals_fg_reset();\n"
            "    }\n"
            "    vk_image_barrier(f->cb, img->image, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,\n"
            "                     VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, 0, VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT);\n"
            "    VkRenderingAttachmentInfo ca = {VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO, NULL, img->view, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, 0, VK_NULL_HANDLE,\n"
            "                                    VK_IMAGE_LAYOUT_UNDEFINED, VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_STORE_OP_STORE, {{{0, 0, 0, 1}}}};\n"
            "    VkRenderingInfo ri = {VK_STRUCTURE_TYPE_RENDERING_INFO, NULL, 0, {{0, 0}, g_p.ext}, 1, 0, 1, &ca, NULL, NULL};\n"
            "    vkCmdBeginRendering(f->cb, &ri);\n"
            "    vkCmdBindPipeline(f->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pipe);\n"
            "    {\n"
            "        VkDescriptorSet hds_ = hud_on_ ? g_p.hud_ds : g_p.dummy_ds;\n"
            "        if (hud_on_) {\n"
            "            static int hud_dr_log_ = 0;\n"
            "            if (!hud_dr_log_ && atomic_load(&g_p.count) >= 120) { hud_dr_log_ = 1; VKLOG(\"present: HUD single-pass composite active f=%llu fg=%d\", (unsigned long long)atomic_load(&g_p.count), fg_res_); }\n"
            "        }\n"
            "        if (fg_res_ > 0) {\n"
            "            VkViewport fvp_ = {0, 0, W, H, 0, 1}; VkRect2D fsc_ = {{0, 0}, g_p.ext};\n"
            "            float fpc_[12] = {0, 0, 1, 1, 0.0f, 0, W, H, 0, W, H, hud_on_ ? 1.0f : 0.0f};\n"
            "            VkDescriptorSet sets_[2] = { (fg_res_ == 2) ? fg_mid_ds_ : fg_curr_ds_, hds_ };\n"
            "            vkCmdSetViewport(f->cb, 0, 1, &fvp_); vkCmdSetScissor(f->cb, 0, 1, &fsc_);\n"
            "            vkCmdBindDescriptorSets(f->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pl, 0, 2, sets_, 0, NULL);\n"
            "            vkCmdPushConstants(f->cb, g_p.pl, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof fpc_, fpc_);\n"
            "        } else {\n"
            "            pc[9] = W; pc[10] = H; pc[11] = hud_on_ ? 1.0f : 0.0f;\n"
            "            VkDescriptorSet sets_[2] = { f->ds, hds_ };\n"
            "            vkCmdSetViewport(f->cb, 0, 1, &vp); vkCmdSetScissor(f->cb, 0, 1, &sc);\n"
            "            vkCmdBindDescriptorSets(f->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pl, 0, 2, sets_, 0, NULL);\n"
            "            vkCmdPushConstants(f->cb, g_p.pl, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof pc, pc);\n"
            "        }\n"
            "    }\n"
            "    vkCmdDraw(f->cb, 3, 1, 0, 0);\n"
            "    vkCmdEndRendering(f->cb);",
            1,
        )
        fg_second_present = (
            "    g_p.fg_pend_ds = (fg_res_ == 2) ? fg_curr_ds_ : VK_NULL_HANDLE;\n"
            "    g_p.fg_pend_hud = (fg_res_ == 2) ? hud_on_ : 0;\n"
            "    return 0;\n"
            "}\n"
            "\n"
            "static void present_fg_second(void) {\n"
            "    VkDescriptorSet fg_curr_ds_ = g_p.fg_pend_ds;\n"
            "    int hud_on_ = g_p.fg_pend_hud;\n"
            "    g_p.fg_pend_ds = VK_NULL_HANDLE;\n"
            "    g_p.fg_pend_hud = 0;\n"
            "    if (!fg_curr_ds_ || g_p.stale || !g_p.sc) return;\n"
            "    float W = (float)g_p.ext.width, H = (float)g_p.ext.height;\n"
            "    frame_t *f2_ = &g_p.fr[g_p.fi]; g_p.fi = (g_p.fi + 1) % NFR;\n"
            "    if (f2_->used) { vkWaitForFences(g_vk.dev, 1, &f2_->fence, VK_TRUE, UINT64_MAX); vkResetFences(g_vk.dev, 1, &f2_->fence); }\n"
            "    uint32_t idx2_ = 0;\n"
            "    VkResult r2_ = vkAcquireNextImageKHR(g_vk.dev, g_p.sc, 250000000ull, f2_->acq, VK_NULL_HANDLE, &idx2_);\n"
            "    if (r2_ == VK_SUCCESS || r2_ == VK_SUBOPTIMAL_KHR) {\n"
            "        if (r2_ == VK_SUBOPTIMAL_KHR) g_p.stale = 1;\n"
            "        present_image *img2_ = &g_p.images[idx2_];\n"
            "        vkResetCommandPool(g_vk.dev, f2_->pool, 0);\n"
            "        VkCommandBufferBeginInfo bi2_ = {VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, NULL, VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT, NULL};\n"
            "        vkBeginCommandBuffer(f2_->cb, &bi2_);\n"
            "        vk_image_barrier(f2_->cb, img2_->image, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,\n"
            "                         VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, 0, VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT);\n"
            "        VkRenderingAttachmentInfo ca2_ = {VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO, NULL, img2_->view, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, 0, VK_NULL_HANDLE,\n"
            "                                          VK_IMAGE_LAYOUT_UNDEFINED, VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_STORE_OP_STORE, {{{0, 0, 0, 1}}}};\n"
            "        VkRenderingInfo ri2_ = {VK_STRUCTURE_TYPE_RENDERING_INFO, NULL, 0, {{0, 0}, g_p.ext}, 1, 0, 1, &ca2_, NULL, NULL};\n"
            "        VkViewport fvp2_ = {0, 0, W, H, 0, 1}; VkRect2D fsc2_ = {{0, 0}, g_p.ext};\n"
            "        float fpc2_[12] = {0, 0, 1, 1, 0.0f, 0, W, H, 0, W, H, hud_on_ ? 1.0f : 0.0f};\n"
            "        VkDescriptorSet sets2_[2] = { fg_curr_ds_, hud_on_ ? g_p.hud_ds : g_p.dummy_ds };\n"
            "        vkCmdBeginRendering(f2_->cb, &ri2_);\n"
            "        vkCmdBindPipeline(f2_->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pipe);\n"
            "        vkCmdSetViewport(f2_->cb, 0, 1, &fvp2_); vkCmdSetScissor(f2_->cb, 0, 1, &fsc2_);\n"
            "        vkCmdBindDescriptorSets(f2_->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pl, 0, 2, sets2_, 0, NULL);\n"
            "        vkCmdPushConstants(f2_->cb, g_p.pl, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof fpc2_, fpc2_);\n"
            "        vkCmdDraw(f2_->cb, 3, 1, 0, 0);\n"
            "        vkCmdEndRendering(f2_->cb);\n"
            "        vk_image_barrier(f2_->cb, img2_->image, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR,\n"
            "                         VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT, VK_PIPELINE_STAGE_2_BOTTOM_OF_PIPE_BIT, 0);\n"
            "        vkEndCommandBuffer(f2_->cb);\n"
            "        VkSemaphoreSubmitInfo w2_ = {VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, NULL, f2_->acq, 0, VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, 0};\n"
            "        VkSemaphoreSubmitInfo s2_ = {VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, NULL, img2_->ready, 0, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, 0};\n"
            "        VkCommandBufferSubmitInfo cbi2_ = {VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO, NULL, f2_->cb, 0};\n"
            "        VkSubmitInfo2 si2_ = {VK_STRUCTURE_TYPE_SUBMIT_INFO_2, NULL, 0, 1u, &w2_, 1, &cbi2_, 1, &s2_};\n"
            "        VkPresentInfoKHR pi2_ = {VK_STRUCTURE_TYPE_PRESENT_INFO_KHR, NULL, 1, &img2_->ready, 1, &g_p.sc, &idx2_, NULL};\n"
            "        AcquireSRWLockExclusive(&g_vk.qlock);\n"
            "        VkResult sr2_ = vkQueueSubmit2(g_vk.q, 1, &si2_, f2_->fence);\n"
            "        if (sr2_ == VK_SUCCESS) (void)vkQueuePresentKHR(g_vk.q, &pi2_);\n"
            "        ReleaseSRWLockExclusive(&g_vk.qlock);\n"
            "        f2_->used = (sr2_ == VK_SUCCESS);\n"
            "    } else { f2_->used = 0; }\n"
            "}"
        )
        assert "    return 0;\n}\n\nstatic unsigned __stdcall present_main" in text, "vk_present.c present_one return anchor missing"
        text = text.replace(
            "    return 0;\n}\n\nstatic unsigned __stdcall present_main",
            fg_second_present + "\n\nstatic unsigned __stdcall present_main",
            1,
        )
        assert "        finish_item(n, &it, 0);\n    }" in text, "vk_present.c finish_item anchor missing"
        text = text.replace(
            "        finish_item(n, &it, 0);\n    }",
            "        finish_item(n, &it, 0);\n        present_fg_second();\n    }",
            1,
        )
        text = text.replace(
            "    if (g_p.pipe) vkDestroyPipeline(g_vk.dev, g_p.pipe, NULL);",
            "    orbitals_fg_shutdown();\n"
            "    if (g_p.pipe) vkDestroyPipeline(g_vk.dev, g_p.pipe, NULL);\n"
            "    if (g_p.hud_pipe) vkDestroyPipeline(g_vk.dev, g_p.hud_pipe, NULL);\n"
            "    if (g_p.hud_view) vkDestroyImageView(g_vk.dev, g_p.hud_view, NULL);\n"
            "    if (g_p.hud_img) { vkDestroyImage(g_vk.dev, g_p.hud_img, NULL); vk_free_mem(&g_p.hud_mem); }\n"
            "    if (g_p.hud_stage) { vkDestroyBuffer(g_vk.dev, g_p.hud_stage, NULL); vk_free_mem(&g_p.hud_stage_mem); }",
            1,
        )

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
        "-mavx2",
        "-mfma",
        "-ffp-contract=off",
        "-O3",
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
        "-O3",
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
        "-O3",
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
        PS5_DIR / "orbitals_fg_ps5.c",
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
    gen_hdr_mtimes = [p.stat().st_mtime for p in out_dir.glob("*.h") if p.is_file()]
    hdr_mtime = max([compat_headers_mtime(), *gen_hdr_mtimes])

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
