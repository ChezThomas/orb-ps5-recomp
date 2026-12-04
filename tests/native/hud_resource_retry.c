/* Exercise the staged HUD initializer with a failing Vulkan device. */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <vulkan/vulkan.h>

#include "orbitals_hud_ps5.h"
typedef struct { VkDeviceMemory mem; VkDeviceSize off; void *map; } vk_alloc;
static struct { VkDevice dev; } g_vk;
static struct {
    int hud_ready;
    VkBuffer hud_stage; VkImage hud_img; VkImageView hud_view; VkDescriptorSet hud_ds;
    vk_alloc hud_stage_mem, hud_mem;
    VkSampler samp; VkDescriptorPool dp; VkDescriptorSetLayout dsl;
} g_p;

enum { BUFFER = 1, STAGE_MEM, MAP, BIND_BUFFER, IMAGE, IMAGE_MEM, BIND_IMAGE, VIEW, SET };
static int failure, live[SET + 1], bad_release, writes;
static unsigned char pixels[ORBITALS_HUD_W * ORBITALS_HUD_H * 4];

static uintptr_t acquire(int kind) {
    if (failure == kind) return 0;
    ++live[kind];
    return (uintptr_t)kind;
}

static void release(uintptr_t handle, int kind) {
    if (handle != (uintptr_t)kind || live[kind] <= 0) ++bad_release;
    else --live[kind];
}

/* Failed creates leave their output unspecified. Only successful handles are owned. */
#define CREATE(kind, type, out) (failure == (kind) ? (*(out) = (type)(uintptr_t)0xff, VK_ERROR_OUT_OF_DEVICE_MEMORY) \
                                                   : (*(out) = (type)acquire(kind), VK_SUCCESS))
#define vkCreateBuffer(d, ci, a, out) CREATE(BUFFER, VkBuffer, out)
#define vkCreateImage(d, ci, a, out) CREATE(IMAGE, VkImage, out)
#define vkCreateImageView(d, ci, a, out) CREATE(VIEW, VkImageView, out)
#define vkAllocateDescriptorSets(d, ci, out) CREATE(SET, VkDescriptorSet, out)
#define vkDestroyBuffer(d, h, a) release((uintptr_t)(h), BUFFER)
#define vkDestroyImage(d, h, a) release((uintptr_t)(h), IMAGE)
#define vkDestroyImageView(d, h, a) release((uintptr_t)(h), VIEW)
#define vkGetBufferMemoryRequirements(d, h, mr) ((mr)->size = sizeof pixels)
#define vkGetImageMemoryRequirements(d, h, mr) ((mr)->size = sizeof pixels)
#define vkBindBufferMemory(d, b, m, o) (failure == BIND_BUFFER ? VK_ERROR_OUT_OF_DEVICE_MEMORY : VK_SUCCESS)
#define vkBindImageMemory(d, i, m, o) (failure == BIND_IMAGE ? VK_ERROR_OUT_OF_DEVICE_MEMORY : VK_SUCCESS)
#define vkUpdateDescriptorSets(d, n, w, nc, c) (++writes)
#define VKRED(...) ((void)0)
#define VKLOG(...) ((void)0)

static int vk_alloc_mem(const VkMemoryRequirements *r, VkMemoryPropertyFlags want, int avoid, vk_alloc *out) {
    int kind = (want & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) ? STAGE_MEM : IMAGE_MEM;
    if (failure == kind) { out->mem = (VkDeviceMemory)(uintptr_t)0xff; return -1; }
    out->mem = (VkDeviceMemory)acquire(kind);
    out->off = 0;
    out->map = (kind == STAGE_MEM && failure != MAP) ? pixels : NULL;
    return out->mem ? 0 : -1;
}

static void vk_free_mem(vk_alloc *a) {
    int kind = (int)(uintptr_t)a->mem;
    if (kind == STAGE_MEM || kind == IMAGE_MEM) release((uintptr_t)a->mem, kind);
    else ++bad_release;
}

#include "hud.inc"

int main(void) {
    for (failure = BUFFER; failure <= SET; ++failure) {
        for (int attempt = 0; attempt < 3; ++attempt) {
            if (ensure_hud_resources() || g_p.hud_ready || writes || bad_release) return failure;
            if (g_p.hud_stage || g_p.hud_img || g_p.hud_view || g_p.hud_ds ||
                g_p.hud_stage_mem.mem || g_p.hud_mem.mem) return failure;
            for (int kind = BUFFER; kind <= SET; ++kind) {
                if (live[kind]) {
                    fprintf(stderr, "failure %d retained resource %d\n", failure, kind);
                    return failure;
                }
            }
        }
    }
    failure = 0;
    if (!ensure_hud_resources() || !ensure_hud_resources() || !g_p.hud_ready || writes != 1) return 10;
    return !(live[BUFFER] == 1 && live[STAGE_MEM] == 1 && live[IMAGE] == 1 &&
             live[IMAGE_MEM] == 1 && live[VIEW] == 1 && live[SET] == 1 && !bad_release);
}
