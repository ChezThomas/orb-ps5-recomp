/*
 * orbitals-ps5-recomp — PS5 VK_KHR_display implementation of runtime/nvn/vk/vk_window.h.
 * Selects 1080p / 1440p / 4K HDMI display mode cleanly on RADV NAVI21.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "vk_window.h"
#include "orbitals_hud_ps5.h"
#include "orbitals_plat_ps5.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_open = 0;
static int g_w = 1920;
static int g_h = 1080;
static int g_hz = 60;
static uint32_t g_serial = 1;

static int parse_res(const char *val, int *ow, int *oh) {
    int pw = 0, ph = 0;
    if (!val || !*val) return 0;
    if (sscanf(val, "%dx%d", &pw, &ph) == 2 && pw >= 640 && ph >= 360 && pw <= 7680 && ph <= 4320) {
        *ow = pw; *oh = ph; return 1;
    }
    if (strstr(val, "2160") || strstr(val, "4k") || strstr(val, "4K")) { *ow = 3840; *oh = 2160; return 1; }
    if (strstr(val, "1440")) { *ow = 2560; *oh = 1440; return 1; }
    if (strstr(val, "1080")) { *ow = 1920; *oh = 1080; return 1; }
    if (strstr(val, "720"))  { *ow = 1280; *oh = 720;  return 1; }
    return 0;
}

static uint32_t abs_diff_u32(uint32_t a, uint32_t b) { return a >= b ? a - b : b - a; }

static int pick_mode(const VkDisplayModePropertiesKHR *modes, uint32_t n, int mw, int mh, int want_120) {
    const uint32_t target = want_120 ? 120000u : 60000u;
    int best = -1;
    for (uint32_t i = 0; i < n; ++i) {
        const VkDisplayModeParametersKHR *p = &modes[i].parameters;
        if (mw > 0 && ((int)p->visibleRegion.width != mw || (int)p->visibleRegion.height != mh)) continue;
        if (best < 0) { best = (int)i; continue; }
        const VkDisplayModeParametersKHR *bp = &modes[best].parameters;
        if (abs_diff_u32(p->refreshRate, target) < abs_diff_u32(bp->refreshRate, target)) best = (int)i;
    }
    return best;
}

int vkw_open(const char *title, int width, int height, int hidden) {
    (void)title; (void)hidden;
    if (width >= 640 && height >= 360) { g_w = width; g_h = height; }
    const char *env_res = getenv("ORBITALS_PS5_RES");
    (void)parse_res(env_res, &g_w, &g_h);
    const char *env_hz = getenv("ORBITALS_PS5_HZ");
    if (env_hz && atoi(env_hz) >= 100) g_hz = 120;
    else g_hz = 60;
    g_open = 1;
    return 0;
}

void vkw_close(void) { g_open = 0; }
int vkw_is_open(void) { return g_open; }

const char *const *vkw_instance_exts(uint32_t *n) {
    static const char *const exts[] = {
        VK_KHR_SURFACE_EXTENSION_NAME,
        VK_KHR_DISPLAY_EXTENSION_NAME,
    };
    *n = 2;
    return exts;
}

int vkw_create_surface(VkInstance inst, VkSurfaceKHR *out) {
    if (!inst || !out || !vkGetInstanceProcAddr) return -1;
    *out = VK_NULL_HANDLE;

    PFN_vkEnumeratePhysicalDevices pEnumPD =
        (PFN_vkEnumeratePhysicalDevices)vkGetInstanceProcAddr(inst, "vkEnumeratePhysicalDevices");
    PFN_vkGetPhysicalDeviceDisplayPropertiesKHR pGetDisp =
        (PFN_vkGetPhysicalDeviceDisplayPropertiesKHR)vkGetInstanceProcAddr(inst, "vkGetPhysicalDeviceDisplayPropertiesKHR");
    PFN_vkGetDisplayModePropertiesKHR pGetModes =
        (PFN_vkGetDisplayModePropertiesKHR)vkGetInstanceProcAddr(inst, "vkGetDisplayModePropertiesKHR");
    PFN_vkGetPhysicalDeviceDisplayPlanePropertiesKHR pGetPlanes =
        (PFN_vkGetPhysicalDeviceDisplayPlanePropertiesKHR)vkGetInstanceProcAddr(inst, "vkGetPhysicalDeviceDisplayPlanePropertiesKHR");
    PFN_vkGetDisplayPlaneSupportedDisplaysKHR pGetPlaneDisps =
        (PFN_vkGetDisplayPlaneSupportedDisplaysKHR)vkGetInstanceProcAddr(inst, "vkGetDisplayPlaneSupportedDisplaysKHR");
    PFN_vkCreateDisplayPlaneSurfaceKHR pCreateSurf =
        (PFN_vkCreateDisplayPlaneSurfaceKHR)vkGetInstanceProcAddr(inst, "vkCreateDisplayPlaneSurfaceKHR");
    if (!pEnumPD || !pGetDisp || !pGetModes || !pGetPlanes || !pCreateSurf) {
        orbitals_ps5_klog("[orbitals-ps5] VK_KHR_display entry points missing\n");
        return -1;
    }

    uint32_t pd_n = 1;
    VkPhysicalDevice pd = VK_NULL_HANDLE;
    if (pEnumPD(inst, &pd_n, &pd) != VK_SUCCESS || pd == VK_NULL_HANDLE) return -1;

    uint32_t disp_n = 0;
    if (pGetDisp(pd, &disp_n, NULL) != VK_SUCCESS || disp_n == 0) return -1;
    VkDisplayPropertiesKHR *disps = (VkDisplayPropertiesKHR *)calloc(disp_n, sizeof(*disps));
    if (!disps) return -1;
    pGetDisp(pd, &disp_n, disps);
    VkDisplayKHR display = disps[0].display;
    free(disps);

    uint32_t mode_n = 0;
    if (pGetModes(pd, display, &mode_n, NULL) != VK_SUCCESS || mode_n == 0) return -1;
    VkDisplayModePropertiesKHR *modes = (VkDisplayModePropertiesKHR *)calloc(mode_n, sizeof(*modes));
    if (!modes) return -1;
    pGetModes(pd, display, &mode_n, modes);

    int want_120 = (g_hz >= 100);
    int idx = pick_mode(modes, mode_n, g_w, g_h, want_120);
    if (idx < 0) idx = pick_mode(modes, mode_n, 1920, 1080, want_120);
    if (idx < 0) idx = pick_mode(modes, mode_n, 0, 0, want_120);
    if (idx < 0) { free(modes); return -1; }

    VkDisplayModeKHR mode = modes[idx].displayMode;
    VkExtent2D extent = modes[idx].parameters.visibleRegion;
    uint32_t rate_mhz = modes[idx].parameters.refreshRate;
    free(modes);

    uint32_t plane_idx = 0, stack_idx = 0;
    uint32_t plane_n = 0;
    if (pGetPlanes(pd, &plane_n, NULL) == VK_SUCCESS && plane_n > 0) {
        VkDisplayPlanePropertiesKHR *planes = (VkDisplayPlanePropertiesKHR *)calloc(plane_n, sizeof(*planes));
        if (planes) {
            pGetPlanes(pd, &plane_n, planes);
            for (uint32_t p = 0; p < plane_n; ++p) {
                if (planes[p].currentDisplay != VK_NULL_HANDLE && planes[p].currentDisplay != display) continue;
                int ok = 1;
                if (pGetPlaneDisps) {
                    uint32_t sn = 0;
                    ok = 0;
                    if (pGetPlaneDisps(pd, p, &sn, NULL) == VK_SUCCESS && sn > 0) {
                        VkDisplayKHR *sd = (VkDisplayKHR *)calloc(sn, sizeof(*sd));
                        if (sd) {
                            pGetPlaneDisps(pd, p, &sn, sd);
                            for (uint32_t j = 0; j < sn; ++j) if (sd[j] == display) { ok = 1; break; }
                            free(sd);
                        }
                    }
                }
                if (ok) { plane_idx = p; stack_idx = planes[p].currentStackIndex; break; }
            }
            free(planes);
        }
    }

    VkDisplaySurfaceCreateInfoKHR sci;
    memset(&sci, 0, sizeof(sci));
    sci.sType = VK_STRUCTURE_TYPE_DISPLAY_SURFACE_CREATE_INFO_KHR;
    sci.displayMode = mode;
    sci.planeIndex = plane_idx;
    sci.planeStackIndex = stack_idx;
    sci.transform = VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    sci.globalAlpha = 1.0f;
    sci.alphaMode = VK_DISPLAY_PLANE_ALPHA_OPAQUE_BIT_KHR;
    sci.imageExtent = extent;

    VkResult vr = pCreateSurf(inst, &sci, NULL, out);
    if (vr != VK_SUCCESS || *out == VK_NULL_HANDLE) {
        char buf[128];
        snprintf(buf, sizeof buf, "[orbitals-ps5] vkCreateDisplayPlaneSurfaceKHR failed vr=%d\n", (int)vr);
        orbitals_ps5_klog(buf);
        return -1;
    }

    g_w = (int)extent.width;
    g_h = (int)extent.height;
    g_hz = (int)((rate_mhz + 500u) / 1000u);
    if (g_hz <= 0) g_hz = 60;
    orbitals_hud_set_display_refresh(g_hz);
    g_serial++;
    char buf[160];
    snprintf(buf, sizeof buf, "[orbitals-ps5] VK_KHR_display surface ready: %dx%d @ %d Hz\n", g_w, g_h, g_hz);
    orbitals_ps5_klog(buf);
    return 0;
}

void vkw_pixel_size(int *w, int *h) { if (w) *w = g_w; if (h) *h = g_h; }
uint32_t vkw_resize_serial(void) { return g_serial; }
int vkw_minimized(void) { return 0; }
int vkw_display_hz(void) { return g_hz; }
void vkw_request_size(int w, int h) { (void)w; (void)h; }
void vkw_request_fullscreen(int on) { (void)on; }
void vkw_set_close_handler(void (*fn)(void)) { (void)fn; }
void vkw_set_title(const char *title) { (void)title; }
