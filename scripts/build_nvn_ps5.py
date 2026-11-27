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


def compat_headers_mtime() -> float:
    mtimes = [p.stat().st_mtime for p in COMPAT_INC.glob("*.h") if p.is_file()]
    for hname in ("orbitals_plat_ps5.h", "orbitals_hud_ps5.h"):
        hp = PS5_DIR / hname
        if hp.is_file():
            mtimes.append(hp.stat().st_mtime)
    return max(mtimes) if mtimes else 0.0


def stage_patched_nvn_file(src: Path, staged_dir: Path) -> Path:
    """Apply minimal PS5 FreeBSD/DMEM/16K-page overrides into build/nvn_ps5/staged/ without touching upstream."""
    name = src.name
    if name not in ("hle_nvn.c", "vk_mem.c", "nxs_rt.c", "vk_shader.c", "vk_pipe.c", "vk_present.c", "vk_replay.c"):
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
    elif name == "vk_present.c":
        # Wire custom Orbitals retro-anime L3+R3 HUD & Control Deck alpha-blended overlay pass
        text = text.replace(
            '#include "present_frag.h"',
            '#include "present_frag.h"\n#include "orbitals_hud_frag.h"\n#include "orbitals_hud_ps5.h"',
            1,
        )
        text = text.replace(
            "    int stretch_wide;\n} g_p;",
            "    int stretch_wide;\n"
            "    /* PS5 Orbitals L3+R3 HUD overlay resources */\n"
            "    VkPipeline hud_pipe; VkFormat hud_pipe_fmt;\n"
            "    VkImage hud_img; VkImageView hud_view; vk_alloc hud_mem;\n"
            "    VkBuffer hud_stage; vk_alloc hud_stage_mem;\n"
            "    VkDescriptorSet hud_ds; int hud_ready; uint64_t hud_prev_ns;\n"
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
    VkResult r = vkCreateGraphicsPipelines(g_vk.dev, g_vk.pcache, 1, &pci, NULL, &g_p.hud_pipe);
    vkDestroyShaderModule(g_vk.dev, vs, NULL); vkDestroyShaderModule(g_vk.dev, fs, NULL);
    if (r != VK_SUCCESS) { VKRED("HUD pipeline create failed (%d)", r); return -1; }
    g_p.hud_pipe_fmt = fmt;
    return 0;
}

static int ensure_hud_resources(void) {
    if (g_p.hud_ready) return (make_hud_pipeline(g_p.fmt) == 0);
    if (make_hud_pipeline(g_p.fmt) != 0) return 0;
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
            "VkDescriptorPoolSize ps = {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, NFR};\n"
            "    VkDescriptorPoolCreateInfo dp = {VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, NULL, 0, NFR, 1, &ps};",
            "VkDescriptorPoolSize ps = {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, NFR + 1};\n"
            "    VkDescriptorPoolCreateInfo dp = {VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, NULL, 0, NFR + 1, 1, &ps};",
            1,
        )
        text = text.replace(
            "    vkBeginCommandBuffer(f->cb, &bi);",
            "    vkBeginCommandBuffer(f->cb, &bi);\n"
            "    { uint64_t hnow_ = now_ns(); if (g_p.hud_prev_ns) orbitals_hud_note_present((double)(hnow_ - g_p.hud_prev_ns) / 1e6, g_p.ext.width, g_p.ext.height); g_p.hud_prev_ns = hnow_; }\n"
            "    orbitals_hud_sync_present_state(&g_p.upscale, &g_p.sharpness);\n"
            "    int hud_on_ = orbitals_hud_is_visible() && ensure_hud_resources();\n"
            "    if (hud_on_ && orbitals_hud_render_rgba((uint8_t *)g_p.hud_stage_mem.map, now_ns())) {\n"
            "        vk_image_barrier(f->cb, g_p.hud_img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,\n"
            "                         VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT);\n"
            "        VkBufferImageCopy hc_ = {0, 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {0, 0, 0}, {ORBITALS_HUD_W, ORBITALS_HUD_H, 1}};\n"
            "        vkCmdCopyBufferToImage(f->cb, g_p.hud_stage, g_p.hud_img, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &hc_);\n"
            "        vk_image_barrier(f->cb, g_p.hud_img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,\n"
            "                         VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);\n"
            "    }",
            1,
        )
        text = text.replace(
            "    vkCmdDraw(f->cb, 3, 1, 0, 0);\n    vkCmdEndRendering(f->cb);",
            "    vkCmdDraw(f->cb, 3, 1, 0, 0);\n"
            "    if (hud_on_) {\n"
            "        VkViewport hvp_ = {0, 0, W, H, 0, 1};\n"
            "        VkRect2D hsc_ = {{0, 0}, g_p.ext};\n"
            "        float hpc_[12] = {0, 0, 1, 1, 0, 0, (float)ORBITALS_HUD_W, (float)ORBITALS_HUD_H, 0, W, H, 0};\n"
            "        vkCmdBindPipeline(f->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.hud_pipe);\n"
            "        vkCmdSetViewport(f->cb, 0, 1, &hvp_); vkCmdSetScissor(f->cb, 0, 1, &hsc_);\n"
            "        vkCmdBindDescriptorSets(f->cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_p.pl, 0, 1, &g_p.hud_ds, 0, NULL);\n"
            "        vkCmdPushConstants(f->cb, g_p.pl, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof hpc_, hpc_);\n"
            "        vkCmdDraw(f->cb, 3, 1, 0, 0);\n"
            "    }\n"
            "    vkCmdEndRendering(f->cb);",
            1,
        )
        text = text.replace(
            "    if (g_p.pipe) vkDestroyPipeline(g_vk.dev, g_p.pipe, NULL);",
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
