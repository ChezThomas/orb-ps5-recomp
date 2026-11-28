/*
 * orbitals-ps5-recomp — Native PS5 Vulkan Compute 2x Optical-Flow FrameGen.
 * Clean-room RADV NAVI21 compute pipeline (fg_luma -> fg_flow -> fg_warp)
 * integrated into vk_present.c with zero per-frame allocations and zero HUD ghosting.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef ORBITALS_FG_PS5_H
#define ORBITALS_FG_PS5_H

#include <stdint.h>
#ifndef VK_NO_PROTOTYPES
#define VK_NO_PROTOTYPES
#endif
#include <vulkan/vulkan.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Initialize / resize FrameGen Vulkan resources lazily for swapchain extent (w x h).
 * Returns 1 if ready, 0 on failure (caller falls back cleanly to normal present). */
int orbitals_fg_ensure(uint32_t w, uint32_t h, VkPipelineLayout present_pl,
                       VkDescriptorSetLayout present_dsl, VkSampler present_samp,
                       const uint32_t *vs_spv, size_t vs_bytes,
                       const uint32_t *fs_spv, size_t fs_bytes);

/* Reset history (call when FrameGen is toggled OFF->ON or after swapchain recreate). */
void orbitals_fg_reset(void);

/* Destroy all Vulkan FrameGen resources (call from vkp_shutdown). */
void orbitals_fg_shutdown(void);

/* Record upscale-to-history + 3-pass compute optical flow & warp into cb.
 * - src_ds / vp / sc / pc: exact arguments normally used by vk_present.c to draw src.view.
 * - out_mid_ds: receives descriptor set sampling the synthesized F_(n-0.5) frame (if return == 2).
 * - out_curr_ds: receives descriptor set sampling the real F_n frame.
 * Returns:
 *   2 = both mid (interpolated) and curr (real) are ready for 2x present!
 *   1 = first history frame seeded; present curr only (no interpolation yet).
 *   0 = error (caller falls back cleanly). */
int orbitals_fg_record(VkCommandBuffer cb, VkDescriptorSet src_ds,
                       const VkViewport *vp, const VkRect2D *sc, const float pc[12],
                       VkDescriptorSet *out_mid_ds, VkDescriptorSet *out_curr_ds);

#ifdef __cplusplus
}
#endif

#endif /* ORBITALS_FG_PS5_H */
