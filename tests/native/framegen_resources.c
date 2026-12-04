/* Exercise the FrameGen image and buffer setup without a console GPU. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vulkan.h>

typedef struct { VkDeviceMemory mem; VkDeviceSize off; } vk_alloc;
static struct { VkDevice dev; } g_vk = { (VkDevice)(uintptr_t)1 };
static const char *fault;
static int fail_at, seen, live[32], next, bound[32], pipeline_calls;

static int fails(const char *op) { return !strcmp(fault, op) && ++seen == fail_at; }
static int get(void) { live[++next] = 1; return next; }
static void put(uintptr_t id) { if (id > 31 || !live[id]) exit(10); live[id] = 0; }
#define CREATE(op, type, out) (fails(op) ? (*(out) = (type)(uintptr_t)99, VK_ERROR_OUT_OF_DEVICE_MEMORY) \
                                         : (*(out) = (type)(uintptr_t)get(), VK_SUCCESS))
#define vkCreateImage(d, i, a, out) CREATE("image", VkImage, out)
#define vkCreateImageView(d, i, a, out) (bound[(uintptr_t)(i)->image] ? CREATE("view", VkImageView, out) : (exit(10), VK_ERROR_UNKNOWN))
#define vkCreateBuffer(d, i, a, out) CREATE("buffer", VkBuffer, out)
#define vkDestroyImage(d, h, a) put((uintptr_t)(h))
#define vkDestroyImageView(d, h, a) put((uintptr_t)(h))
#define vkDestroyBuffer(d, h, a) put((uintptr_t)(h))
#define vkGetImageMemoryRequirements(d, h, req) ((req)->size = 4096)
#define vkGetBufferMemoryRequirements(d, h, req) ((req)->size = 64)
#define vkBindImageMemory(d, h, m, o) (fails("bind") ? VK_ERROR_OUT_OF_DEVICE_MEMORY : (bound[(uintptr_t)(h)] = 1, VK_SUCCESS))
#define vkBindBufferMemory(d, h, m, o) (fails("buffer-bind") ? VK_ERROR_OUT_OF_DEVICE_MEMORY : (bound[(uintptr_t)(h)] = 1, VK_SUCCESS))
#define vkDestroyPipeline(...) exit(10)
#define vkDestroyPipelineLayout(...) exit(10)
#define vkDestroyDescriptorSetLayout(...) exit(10)
#define vkDestroyDescriptorPool(...) exit(10)
#define vkDeviceWaitIdle(...) exit(10)
#define VKRED(...) ((void)0)

static int vk_alloc_mem(const VkMemoryRequirements *req, int flags, int avoid, vk_alloc *out) {
    if (fails(req->size == 64 ? "buffer-allocation" : "allocation")) return -1;
    out->mem = (VkDeviceMemory)(uintptr_t)get();
    out->off = 0;
    return 0;
}
static void vk_free_mem(vk_alloc *a) { if (a->mem) put((uintptr_t)a->mem); }
#define make_copy_pipe(...) (++pipeline_calls, 0)
#include "resources.inc"

static int setup(void) {
    return orbitals_fg_ensure(1920, 1080, (VkPipelineLayout)(uintptr_t)1,
                              (VkDescriptorSetLayout)(uintptr_t)1, (VkSampler)(uintptr_t)1,
                              NULL, 0, NULL, 0);
}
static int empty(void) {
    for (int i = 1; i <= next; ++i) if (live[i]) return 0;
    return 1;
}
int main(int argc, char **argv) {
    const int images = strncmp(argv[1], "buffer", 6) != 0;
    for (fail_at = 1; fail_at <= (images ? 6 : 1); ++fail_at) {
        fault = argv[1];
        seen = next = pipeline_calls = 0;
        memset(bound, 0, sizeof bound);
        if (setup() || pipeline_calls || !empty()) return 1;
        fault = "";
        next = 0;
        if (!setup() || pipeline_calls != 1 || !bound[(uintptr_t)g_fg.sad_buf]) return 2;
        orbitals_fg_shutdown();
        if (!empty()) return 3;
    }
    return 0;
}
