/*
 * orbitals-ps5-recomp — Native PS5 Vulkan Compute 2x Optical-Flow FrameGen.
 * Clean-room RADV NAVI21 implementation:
 *   Pass 0 (graphics): render upscaled src.view -> hist[cur] (1920x1080 RGBA8, no HUD)
 *   Pass 1 (compute):  fg_luma.comp -> 480x270 R8 luma + global scene-cut SAD
 *   Pass 2 (compute):  fg_flow.comp -> 480x270 RG16F coarse-to-fine 5x5 SAD optical flow
 *   Pass 3 (compute):  fg_warp.comp -> 1920x1080 RGBA8 motion-compensated F_(n-0.5)
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "orbitals_fg_ps5.h"
#include "vk_internal.h"
#include "fg_luma_comp.h"
#include "fg_flow_comp.h"
#include "fg_warp_comp.h"

#include <string.h>

typedef struct {
    VkImage img;
    VkImageView view;
    vk_alloc mem;
} fg_img_t;

typedef struct {
    uint32_t full_w, full_h;
    uint32_t low_w, low_h;
    uint32_t has_prev, flags;
    float cut_thresh, pad0;
} fg_pc_t;

static struct {
    int ready;
    int layouts_inited;
    uint32_t w, h, lw, lh;
    int cur;
    int has_prev;
    uint64_t generated;

    VkPipelineLayout present_pl;
    VkDescriptorSetLayout present_dsl;
    VkSampler samp;
    VkPipeline copy_pipe;

    VkDescriptorSetLayout dsl_luma, dsl_flow, dsl_warp;
    VkPipelineLayout pl_luma, pl_flow, pl_warp;
    VkPipeline pipe_luma, pipe_flow, pipe_warp;
    VkDescriptorPool dp;

    VkDescriptorSet ds_luma[2], ds_flow[2], ds_warp[2];
    VkDescriptorSet ds_pres_hist[2], ds_pres_mid;

    fg_img_t hist[2];
    fg_img_t mid;
    fg_img_t luma[2];
    fg_img_t flow;

    VkBuffer sad_buf;
    vk_alloc sad_mem;
} g_fg;

static int make_img(fg_img_t *o, uint32_t w, uint32_t h, VkFormat fmt, VkImageUsageFlags usage) {
    VkImageCreateInfo ic = {
        VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, NULL, 0, VK_IMAGE_TYPE_2D, fmt,
        {w, h, 1}, 1, 1, VK_SAMPLE_COUNT_1_BIT, VK_IMAGE_TILING_OPTIMAL,
        usage, VK_SHARING_MODE_EXCLUSIVE, 0, NULL, VK_IMAGE_LAYOUT_UNDEFINED
    };
    fg_img_t image = {0};
    if (vkCreateImage(g_vk.dev, &ic, NULL, &image.img) != VK_SUCCESS) return -1;
    VkMemoryRequirements mr;
    vkGetImageMemoryRequirements(g_vk.dev, image.img, &mr);
    if (vk_alloc_mem(&mr, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, 0, &image.mem)) {
        vkDestroyImage(g_vk.dev, image.img, NULL);
        return -1;
    }
    VkImageViewCreateInfo vc = {
        VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, NULL, 0, image.img, VK_IMAGE_VIEW_TYPE_2D,
        fmt, {0}, {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}
    };
    if (vkBindImageMemory(g_vk.dev, image.img, image.mem.mem, image.mem.off) != VK_SUCCESS ||
        vkCreateImageView(g_vk.dev, &vc, NULL, &image.view) != VK_SUCCESS) {
        vkDestroyImage(g_vk.dev, image.img, NULL);
        vk_free_mem(&image.mem);
        return -1;
    }
    *o = image;
    return 0;
}

static void free_img(fg_img_t *o) {
    if (o->view) vkDestroyImageView(g_vk.dev, o->view, NULL);
    if (o->img) {
        vkDestroyImage(g_vk.dev, o->img, NULL);
        vk_free_mem(&o->mem);
    }
    memset(o, 0, sizeof *o);
}

static VkShaderModule fg_mod(const uint32_t *spv, size_t bytes, const char *name) {
    VkShaderModuleCreateInfo ci = {VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, NULL, 0, bytes, spv};
    VkShaderModule m = VK_NULL_HANDLE;
    vk_module(&ci, &m, name, "framegen");
    return m;
}

static int make_comp_pipe(const uint32_t *spv, size_t bytes, const char *name,
                          const VkDescriptorSetLayoutBinding *binds, uint32_t nbinds,
                          VkDescriptorSetLayout *out_dsl, VkPipelineLayout *out_pl, VkPipeline *out_pipe) {
    VkDescriptorSetLayoutCreateInfo dci = {VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO, NULL, 0, nbinds, binds};
    if (vkCreateDescriptorSetLayout(g_vk.dev, &dci, NULL, out_dsl) != VK_SUCCESS) return -1;
    VkPushConstantRange pcr = {VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(fg_pc_t)};
    VkPipelineLayoutCreateInfo plci = {VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, NULL, 0, 1, out_dsl, 1, &pcr};
    if (vkCreatePipelineLayout(g_vk.dev, &plci, NULL, out_pl) != VK_SUCCESS) return -1;
    VkShaderModule sm = fg_mod(spv, bytes, name);
    if (!sm) return -1;
    VkComputePipelineCreateInfo pci = {
        VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO, NULL, 0,
        {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, NULL, 0, VK_SHADER_STAGE_COMPUTE_BIT, sm, "main", NULL},
        *out_pl, VK_NULL_HANDLE, -1
    };
    VkResult r = vkCreateComputePipelines(g_vk.dev, g_vk.pcache, 1, &pci, NULL, out_pipe);
    vkDestroyShaderModule(g_vk.dev, sm, NULL);
    return (r == VK_SUCCESS) ? 0 : -1;
}

static int make_copy_pipe(VkPipelineLayout present_pl,
                          const uint32_t *vs_spv, size_t vs_bytes,
                          const uint32_t *fs_spv, size_t fs_bytes) {
    VkShaderModule vs = fg_mod(vs_spv, vs_bytes, "fg-copy-vs");
    VkShaderModule fs = fg_mod(fs_spv, fs_bytes, "fg-copy-fs");
    if (!vs || !fs) {
        if (vs) vkDestroyShaderModule(g_vk.dev, vs, NULL);
        if (fs) vkDestroyShaderModule(g_vk.dev, fs, NULL);
        return -1;
    }
    VkFormat fmt = VK_FORMAT_R8G8B8A8_UNORM;
    VkPipelineShaderStageCreateInfo st[2] = {
        {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, NULL, 0, VK_SHADER_STAGE_VERTEX_BIT, vs, "main", NULL},
        {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, NULL, 0, VK_SHADER_STAGE_FRAGMENT_BIT, fs, "main", NULL}
    };
    VkPipelineVertexInputStateCreateInfo vi = {VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
    VkPipelineInputAssemblyStateCreateInfo ia = {VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO, NULL, 0, VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST, VK_FALSE};
    VkPipelineViewportStateCreateInfo vp = {VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO, NULL, 0, 1, NULL, 1, NULL};
    VkPipelineRasterizationStateCreateInfo rs = {
        VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO, NULL, 0, VK_FALSE, VK_FALSE,
        VK_POLYGON_MODE_FILL, VK_CULL_MODE_NONE, VK_FRONT_FACE_COUNTER_CLOCKWISE, VK_FALSE, 0, 0, 0, 1.0f
    };
    VkPipelineMultisampleStateCreateInfo ms = {VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO, NULL, 0, VK_SAMPLE_COUNT_1_BIT};
    VkPipelineColorBlendAttachmentState ba = {VK_FALSE, 0, 0, 0, 0, 0, 0, 0xf};
    VkPipelineColorBlendStateCreateInfo cb = {VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO, NULL, 0, VK_FALSE, 0, 1, &ba};
    VkDynamicState dyn[2] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
    VkPipelineDynamicStateCreateInfo ds = {VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO, NULL, 0, 2, dyn};
    VkPipelineRenderingCreateInfo ri = {VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO, NULL, 0, 1, &fmt, VK_FORMAT_UNDEFINED, VK_FORMAT_UNDEFINED};
    VkGraphicsPipelineCreateInfo pci = {
        VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO, &ri, 0, 2, st, &vi, &ia, NULL, &vp, &rs, &ms, NULL, &cb, &ds,
        present_pl, VK_NULL_HANDLE, 0, VK_NULL_HANDLE, -1
    };
    VkResult r = vkCreateGraphicsPipelines(g_vk.dev, g_vk.pcache, 1, &pci, NULL, &g_fg.copy_pipe);
    vkDestroyShaderModule(g_vk.dev, vs, NULL);
    vkDestroyShaderModule(g_vk.dev, fs, NULL);
    return (r == VK_SUCCESS) ? 0 : -1;
}

void orbitals_fg_reset(void) {
    g_fg.has_prev = 0;
    g_fg.cur = 0;
}

void orbitals_fg_shutdown(void) {
    if (!g_vk.dev) { memset(&g_fg, 0, sizeof g_fg); return; }
    if (g_fg.copy_pipe) vkDestroyPipeline(g_vk.dev, g_fg.copy_pipe, NULL);
    if (g_fg.pipe_luma) vkDestroyPipeline(g_vk.dev, g_fg.pipe_luma, NULL);
    if (g_fg.pipe_flow) vkDestroyPipeline(g_vk.dev, g_fg.pipe_flow, NULL);
    if (g_fg.pipe_warp) vkDestroyPipeline(g_vk.dev, g_fg.pipe_warp, NULL);
    if (g_fg.pl_luma) vkDestroyPipelineLayout(g_vk.dev, g_fg.pl_luma, NULL);
    if (g_fg.pl_flow) vkDestroyPipelineLayout(g_vk.dev, g_fg.pl_flow, NULL);
    if (g_fg.pl_warp) vkDestroyPipelineLayout(g_vk.dev, g_fg.pl_warp, NULL);
    if (g_fg.dsl_luma) vkDestroyDescriptorSetLayout(g_vk.dev, g_fg.dsl_luma, NULL);
    if (g_fg.dsl_flow) vkDestroyDescriptorSetLayout(g_vk.dev, g_fg.dsl_flow, NULL);
    if (g_fg.dsl_warp) vkDestroyDescriptorSetLayout(g_vk.dev, g_fg.dsl_warp, NULL);
    if (g_fg.dp) vkDestroyDescriptorPool(g_vk.dev, g_fg.dp, NULL);
    free_img(&g_fg.hist[0]);
    free_img(&g_fg.hist[1]);
    free_img(&g_fg.mid);
    free_img(&g_fg.luma[0]);
    free_img(&g_fg.luma[1]);
    free_img(&g_fg.flow);
    if (g_fg.sad_buf) {
        vkDestroyBuffer(g_vk.dev, g_fg.sad_buf, NULL);
        vk_free_mem(&g_fg.sad_mem);
    }
    memset(&g_fg, 0, sizeof g_fg);
}

int orbitals_fg_ensure(uint32_t w, uint32_t h, VkPipelineLayout present_pl,
                       VkDescriptorSetLayout present_dsl, VkSampler present_samp,
                       const uint32_t *vs_spv, size_t vs_bytes,
                       const uint32_t *fs_spv, size_t fs_bytes) {
    if (!w || !h || !present_pl || !present_dsl || !present_samp) return 0;
    if (g_fg.ready && g_fg.w == w && g_fg.h == h) return 1;
    if (g_fg.ready) {
        vkDeviceWaitIdle(g_vk.dev);
        orbitals_fg_shutdown();
    }

    uint32_t lw = (w + 3u) / 4u;
    uint32_t lh = (h + 3u) / 4u;
    g_fg.w = w; g_fg.h = h; g_fg.lw = lw; g_fg.lh = lh;
    g_fg.present_pl = present_pl;
    g_fg.present_dsl = present_dsl;
    g_fg.samp = present_samp;

    VkImageUsageFlags full_u = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT |
                               VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
    VkImageUsageFlags comp_u = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_STORAGE_BIT;

    if (make_img(&g_fg.hist[0], w, h, VK_FORMAT_R8G8B8A8_UNORM, full_u) ||
        make_img(&g_fg.hist[1], w, h, VK_FORMAT_R8G8B8A8_UNORM, full_u) ||
        make_img(&g_fg.mid, w, h, VK_FORMAT_R8G8B8A8_UNORM, comp_u | VK_IMAGE_USAGE_TRANSFER_SRC_BIT) ||
        make_img(&g_fg.luma[0], lw, lh, VK_FORMAT_R8_UNORM, comp_u) ||
        make_img(&g_fg.luma[1], lw, lh, VK_FORMAT_R8_UNORM, comp_u) ||
        make_img(&g_fg.flow, lw, lh, VK_FORMAT_R16G16_SFLOAT, comp_u)) {
        VKRED("framegen: failed allocating history/flow images");
        orbitals_fg_shutdown();
        return 0;
    }

    VkBufferCreateInfo bci = {
        VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, NULL, 0, 64,
        VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT,
        VK_SHARING_MODE_EXCLUSIVE, 0, NULL
    };
    VkBuffer sad_buf;
    vk_alloc sad_mem;
    if (vkCreateBuffer(g_vk.dev, &bci, NULL, &sad_buf) != VK_SUCCESS) { orbitals_fg_shutdown(); return 0; }
    VkMemoryRequirements bmr;
    vkGetBufferMemoryRequirements(g_vk.dev, sad_buf, &bmr);
    if (vk_alloc_mem(&bmr, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, 0, &sad_mem)) {
        vkDestroyBuffer(g_vk.dev, sad_buf, NULL);
        orbitals_fg_shutdown();
        return 0;
    }
    g_fg.sad_buf = sad_buf;
    g_fg.sad_mem = sad_mem;
    if (vkBindBufferMemory(g_vk.dev, sad_buf, sad_mem.mem, sad_mem.off) != VK_SUCCESS) {
        orbitals_fg_shutdown();
        return 0;
    }

    if (make_copy_pipe(present_pl, vs_spv, vs_bytes, fs_spv, fs_bytes)) { orbitals_fg_shutdown(); return 0; }

    VkDescriptorSetLayoutBinding b_luma[4] = {
        {0, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {2, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {3, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
    };
    VkDescriptorSetLayoutBinding b_flow[4] = {
        {0, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {2, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {3, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
    };
    VkDescriptorSetLayoutBinding b_warp[5] = {
        {0, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {2, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {3, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {4, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
    };
    if (make_comp_pipe(fg_luma_comp_spv, sizeof fg_luma_comp_spv, "fg-luma", b_luma, 4, &g_fg.dsl_luma, &g_fg.pl_luma, &g_fg.pipe_luma) ||
        make_comp_pipe(fg_flow_comp_spv, sizeof fg_flow_comp_spv, "fg-flow", b_flow, 4, &g_fg.dsl_flow, &g_fg.pl_flow, &g_fg.pipe_flow) ||
        make_comp_pipe(fg_warp_comp_spv, sizeof fg_warp_comp_spv, "fg-warp", b_warp, 5, &g_fg.dsl_warp, &g_fg.pl_warp, &g_fg.pipe_warp)) {
        VKRED("framegen: failed creating compute pipelines");
        orbitals_fg_shutdown();
        return 0;
    }

    VkDescriptorPoolSize ps[3] = {
        {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 6},
        {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 18},
        {VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 6},
    };
    VkDescriptorPoolCreateInfo dpci = {VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, NULL, 0, 9, 3, ps};
    if (vkCreateDescriptorPool(g_vk.dev, &dpci, NULL, &g_fg.dp) != VK_SUCCESS) { orbitals_fg_shutdown(); return 0; }

    VkDescriptorSetLayout dsls[9] = {
        g_fg.dsl_luma, g_fg.dsl_luma,
        g_fg.dsl_flow, g_fg.dsl_flow,
        g_fg.dsl_warp, g_fg.dsl_warp,
        present_dsl, present_dsl, present_dsl
    };
    VkDescriptorSet sets[9] = {0};
    VkDescriptorSetAllocateInfo dai = {VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, NULL, g_fg.dp, 9, dsls};
    if (vkAllocateDescriptorSets(g_vk.dev, &dai, sets) != VK_SUCCESS) { orbitals_fg_shutdown(); return 0; }
    g_fg.ds_luma[0] = sets[0]; g_fg.ds_luma[1] = sets[1];
    g_fg.ds_flow[0] = sets[2]; g_fg.ds_flow[1] = sets[3];
    g_fg.ds_warp[0] = sets[4]; g_fg.ds_warp[1] = sets[5];
    g_fg.ds_pres_hist[0] = sets[6]; g_fg.ds_pres_hist[1] = sets[7];
    g_fg.ds_pres_mid = sets[8];

    VkDescriptorBufferInfo bi_sad = {g_fg.sad_buf, 0, 16};
    for (int c = 0; c < 2; ++c) {
        int p = c ^ 1;
        VkDescriptorImageInfo ih_c = {g_fg.samp, g_fg.hist[c].view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorImageInfo ih_p = {g_fg.samp, g_fg.hist[p].view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorImageInfo il_cs = {g_fg.samp, g_fg.luma[c].view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorImageInfo il_ps = {g_fg.samp, g_fg.luma[p].view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorImageInfo il_cg = {VK_NULL_HANDLE, g_fg.luma[c].view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorImageInfo if_g  = {VK_NULL_HANDLE, g_fg.flow.view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorImageInfo if_s  = {g_fg.samp, g_fg.flow.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorImageInfo im_g  = {VK_NULL_HANDLE, g_fg.mid.view, VK_IMAGE_LAYOUT_GENERAL};

        VkWriteDescriptorSet ws[14] = {
            /* luma pass */
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_luma[c], 0, 0, 1, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, NULL, &bi_sad, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_luma[c], 1, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &ih_c, NULL, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_luma[c], 2, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &il_ps, NULL, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_luma[c], 3, 0, 1, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, &il_cg, NULL, NULL},
            /* flow pass */
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_flow[c], 0, 0, 1, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, NULL, &bi_sad, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_flow[c], 1, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &il_cs, NULL, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_flow[c], 2, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &il_ps, NULL, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_flow[c], 3, 0, 1, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, &if_g, NULL, NULL},
            /* warp pass */
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_warp[c], 0, 0, 1, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, NULL, &bi_sad, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_warp[c], 1, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &ih_c, NULL, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_warp[c], 2, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &ih_p, NULL, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_warp[c], 3, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &if_s, NULL, NULL},
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_warp[c], 4, 0, 1, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, &im_g, NULL, NULL},
            /* present hist[c] */
            {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_pres_hist[c], 0, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &ih_c, NULL, NULL},
        };
        vkUpdateDescriptorSets(g_vk.dev, 14, ws, 0, NULL);
    }
    VkDescriptorImageInfo im_s = {g_fg.samp, g_fg.mid.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
    VkWriteDescriptorSet wm = {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, NULL, g_fg.ds_pres_mid, 0, 0, 1, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, &im_s, NULL, NULL};
    vkUpdateDescriptorSets(g_vk.dev, 1, &wm, 0, NULL);

    g_fg.ready = 1;
    g_fg.layouts_inited = 0;
    g_fg.cur = 0;
    g_fg.has_prev = 0;
    VKLOG("framegen: native PS5 Vulkan 2x optical-flow initialized (%ux%u, flow %ux%u)", w, h, lw, lh);
    return 1;
}

int orbitals_fg_record(VkCommandBuffer cb, VkDescriptorSet src_ds,
                       const VkViewport *vp, const VkRect2D *sc, const float pc[12],
                       VkDescriptorSet *out_mid_ds, VkDescriptorSet *out_curr_ds) {
    if (!g_fg.ready) return 0;

    if (!g_fg.layouts_inited) {
        g_fg.layouts_inited = 1;
        /* Seed prev/mid/flow layouts cleanly so descriptors are always valid */
        vk_image_barrier(cb, g_fg.hist[1].img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                         VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
        vk_image_barrier(cb, g_fg.luma[1].img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                         VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
        vk_image_barrier(cb, g_fg.flow.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                         VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
        vk_image_barrier(cb, g_fg.mid.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                         VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0, VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
    }

    int c = g_fg.cur;
    int had_prev = g_fg.has_prev;

    /* Pass 0: render upscaled src.view (no HUD) into hist[c] */
    vk_image_barrier(cb, g_fg.hist[c].img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
                     VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT | VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, 0,
                     VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT);
    VkRenderingAttachmentInfo ca = {
        VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO, NULL, g_fg.hist[c].view, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
        0, VK_NULL_HANDLE, VK_IMAGE_LAYOUT_UNDEFINED, VK_ATTACHMENT_LOAD_OP_CLEAR, VK_ATTACHMENT_STORE_OP_STORE, {{{0, 0, 0, 1}}}
    };
    VkRenderingInfo ri = {VK_STRUCTURE_TYPE_RENDERING_INFO, NULL, 0, {{0, 0}, {g_fg.w, g_fg.h}}, 1, 0, 1, &ca, NULL, NULL};
    vkCmdBeginRendering(cb, &ri);
    vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_fg.copy_pipe);
    vkCmdSetViewport(cb, 0, 1, vp);
    vkCmdSetScissor(cb, 0, 1, sc);
    VkDescriptorSet sets2[2] = {src_ds, src_ds};
    vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g_fg.present_pl, 0, 2, sets2, 0, NULL);
    float copy_pc[12];
    memcpy(copy_pc, pc, sizeof copy_pc);
    copy_pc[11] = 0.0f; /* never bake HUD into FrameGen history */
    vkCmdPushConstants(cb, g_fg.present_pl, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof copy_pc, copy_pc);
    vkCmdDraw(cb, 3, 1, 0, 0);
    vkCmdEndRendering(cb);

    vk_image_barrier(cb, g_fg.hist[c].img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                     VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT,
                     VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT | VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);

    /* Pass 1: 480x270 Rec.709 luma downsample + global scene-cut SAD */
    /* Finish the previous frame's SAD reads before clearing its shared buffer. */
    vk_mem_barrier(cb, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
                   VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT);
    vkCmdFillBuffer(cb, g_fg.sad_buf, 0, 16, 0);
    vk_mem_barrier(cb, VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT,
                   VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
    vk_image_barrier(cb, g_fg.luma[c].img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_GENERAL,
                     VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);

    fg_pc_t fpc = {g_fg.w, g_fg.h, g_fg.lw, g_fg.lh, (uint32_t)had_prev, 0u, 0.18f, 0.0f};
    uint32_t gx_low = (g_fg.lw + 15u) / 16u;
    uint32_t gy_low = (g_fg.lh + 15u) / 16u;

    vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pipe_luma);
    vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pl_luma, 0, 1, &g_fg.ds_luma[c], 0, NULL);
    vkCmdPushConstants(cb, g_fg.pl_luma, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof fpc, &fpc);
    vkCmdDispatch(cb, gx_low, gy_low, 1);

    vk_image_barrier(cb, g_fg.luma[c].img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                     VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
                     VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);

    if (had_prev) {
        vk_mem_barrier(cb, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
                       VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_READ_BIT);
        /* Pass 2: 480x270 coarse-to-fine 5x5 SAD optical flow */
        vk_image_barrier(cb, g_fg.flow.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_GENERAL,
                         VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
        vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pipe_flow);
        vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pl_flow, 0, 1, &g_fg.ds_flow[c], 0, NULL);
        vkCmdPushConstants(cb, g_fg.pl_flow, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof fpc, &fpc);
        vkCmdDispatch(cb, gx_low, gy_low, 1);

        vk_image_barrier(cb, g_fg.flow.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                         VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
                         VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);

        /* Pass 3: 1920x1080 motion-compensated F_(n-0.5) warp + scene-cut & static UI guard */
        vk_image_barrier(cb, g_fg.mid.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_GENERAL,
                         VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
        vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pipe_warp);
        vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_COMPUTE, g_fg.pl_warp, 0, 1, &g_fg.ds_warp[c], 0, NULL);
        vkCmdPushConstants(cb, g_fg.pl_warp, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof fpc, &fpc);
        vkCmdDispatch(cb, (g_fg.w + 15u) / 16u, (g_fg.h + 15u) / 16u, 1);

        vk_image_barrier(cb, g_fg.mid.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                         VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
                         VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
        g_fg.generated++;
    }

    if (out_mid_ds) *out_mid_ds = g_fg.ds_pres_mid;
    if (out_curr_ds) *out_curr_ds = g_fg.ds_pres_hist[c];

    g_fg.cur = c ^ 1;
    g_fg.has_prev = 1;
    return had_prev ? 2 : 1;
}
