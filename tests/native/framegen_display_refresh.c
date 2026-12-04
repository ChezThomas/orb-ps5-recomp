/* Exercise the PS5 window and HUD against a display offering 1080p60 and one 4K mode. */
#include "orbitals_hud_ps5.h"
#include "orbitals_plat_ps5.h"
#include "vk_window.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t rate;

void orbitals_scene_request(int height) { (void)height; }
void orbitals_ps5_klog(const char *msg) { (void)msg; }
int orbitals_mem_query_arena(OrbitalsPs5Arena *out) { (void)out; return 0; }

static VkResult VKAPI_CALL devices(VkInstance inst, uint32_t *n, VkPhysicalDevice *out) {
    *n = 1;
    if (out) *out = (VkPhysicalDevice)1;
    return VK_SUCCESS;
}

static VkResult VKAPI_CALL displays(VkPhysicalDevice pd, uint32_t *n, VkDisplayPropertiesKHR *out) {
    *n = 1;
    if (out) out->display = (VkDisplayKHR)1;
    return VK_SUCCESS;
}

static VkResult VKAPI_CALL modes(VkPhysicalDevice pd, VkDisplayKHR display, uint32_t *n,
                                 VkDisplayModePropertiesKHR *out) {
    *n = 2;
    if (out) {
        out[0] = (VkDisplayModePropertiesKHR){(VkDisplayModeKHR)1, {{1920, 1080}, 60000}};
        out[1] = (VkDisplayModePropertiesKHR){(VkDisplayModeKHR)2, {{3840, 2160}, rate}};
    }
    return VK_SUCCESS;
}

static VkResult VKAPI_CALL planes(VkPhysicalDevice pd, uint32_t *n, VkDisplayPlanePropertiesKHR *out) {
    *n = 1;
    if (out) *out = (VkDisplayPlanePropertiesKHR){0};
    return VK_SUCCESS;
}

static VkResult VKAPI_CALL surface(VkInstance inst, const VkDisplaySurfaceCreateInfoKHR *info,
                                   const VkAllocationCallbacks *allocator, VkSurfaceKHR *out) {
    if (info->displayMode != (VkDisplayModeKHR)2) return VK_ERROR_INITIALIZATION_FAILED;
    *out = (VkSurfaceKHR)1;
    return VK_SUCCESS;
}

static PFN_vkVoidFunction VKAPI_CALL lookup(VkInstance inst, const char *name) {
    if (!strcmp(name, "vkEnumeratePhysicalDevices")) return (PFN_vkVoidFunction)devices;
    if (!strcmp(name, "vkGetPhysicalDeviceDisplayPropertiesKHR")) return (PFN_vkVoidFunction)displays;
    if (!strcmp(name, "vkGetDisplayModePropertiesKHR")) return (PFN_vkVoidFunction)modes;
    if (!strcmp(name, "vkGetPhysicalDeviceDisplayPlanePropertiesKHR")) return (PFN_vkVoidFunction)planes;
    if (!strcmp(name, "vkCreateDisplayPlaneSurfaceKHR")) return (PFN_vkVoidFunction)surface;
    return NULL;
}

PFN_vkGetInstanceProcAddr vkGetInstanceProcAddr = lookup;

int main(void) {
    const struct { uint32_t rate; int enabled; } modes[] = {
        {30000, 0}, {50000, 0}, {59940, 1}, {60000, 1}, {120000, 1}, {30000, 0},
    };
    VkSurfaceKHR out;
    orbitals_hud_set_framegen(1);
    for (size_t i = 0; i < sizeof modes / sizeof modes[0]; ++i) {
        rate = modes[i].rate;
        if (vkw_open("test", 3840, 2160, 0) || vkw_create_surface((VkInstance)1, &out)) return 1;
        int enabled = orbitals_hud_framegen_enabled();
        printf("%u %d\n", rate, enabled);
        if (enabled != modes[i].enabled) return 2;
    }
    orbitals_hud_set_framegen(0);
    rate = 120000;
    if (vkw_create_surface((VkInstance)1, &out)) return 3;
    return orbitals_hud_framegen_enabled() ? 4 : 0;
}
