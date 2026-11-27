/*
 * orbitals-ps5-recomp — PS5 replacement for upstream runtime/nvn/host/nvn_host.c.
 * Routes NVN dirty-page fault hooks & sigsetjmp guards through orbitals_vm_ps5.c.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "dm.h"
#include "hle_registry.h"
#include "ctl_gfx.h"
#include "orbitals_plat_ps5.h"

#include <errno.h>
#include <sched.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

/* runtime/nvn_hook.c callbacks */
void swr_nvn_log(const char *s);
void swr_nvn_fatal(const char *s);
void swr_nvn_frame(void);
uint64_t swr_nvn_slot_addr(unsigned index);
const char *swr_nvn_log_dir(void);
void swr_nvn_vi_crop(int c[4]);
NxwGuestCpu *swr_nvn_cur_cpu(void);
uint64_t swr_nvn_guest_call(uint64_t va, int n, const uint64_t *args);
uint64_t swr_nvn_guest_ns(void);
void swr_nvn_symbol(uint64_t a, char *out, size_t n);
int swr_nvn_quiet_faults(void);

uint64_t g_t0_ns;
struct dm_flags g_flag;
_Thread_local _Atomic int dm_host_work;
dm_gfx_ctl_ops dm_gfx_ctl;
__thread sigjmp_buf *nvn_guard_cur_ps5;

void nxrt_logf(const char *fmt, ...) {
    char b[1600];
    va_list a;
    va_start(a, fmt);
    int n = vsnprintf(b, sizeof b - 2, fmt, a);
    va_end(a);
    if (n < 0) return;
    if (n > (int)sizeof b - 2) n = (int)sizeof b - 2;
    b[n] = '\n';
    b[n + 1] = 0;
    swr_nvn_log(b);
}

void nxrt_die(const char *fmt, ...) {
    char b[1600];
    va_list a;
    va_start(a, fmt);
    vsnprintf(b, sizeof b, fmt, a);
    va_end(a);
    swr_nvn_fatal(b);
    ExitProcess(1);
}

uint64_t now_ns(void) { return plat_now_ns(); }
uint64_t guest_ns(void) { return swr_nvn_guest_ns(); }
void dm_guest_frame_tick(void) {
    static uint64_t s_frames = 0;
    orbitals_ps5_watchdog_note_frame(++s_frames);
    swr_nvn_frame();
}
void dm_vi_layer_crop(int c[4]) { swr_nvn_vi_crop(c); }
NxwGuestCpu *nxrt_cur_cpu(void) { return swr_nvn_cur_cpu(); }
uint64_t nxrt_guest_call(uint64_t va, int n, const uint64_t *args) { return swr_nvn_guest_call(va, n, args); }
void dm_backtrace(uint64_t fp) { LOG("guest frame pointer %#llx", (unsigned long long)fp); }
module_t *module_of(const void *p) { (void)p; return NULL; }
int dm_sdk_major(void) { return 19; }
void nxrt_symbolize(uint64_t a, char *out, size_t n) { swr_nvn_symbol(a, out, n); }
void nxrt_log_summary(void) {}
const char *nxrt_log_path(void) { return swr_nvn_log_dir(); }
uint32_t nxrt_hle_calls(const char *name) { (void)name; return 0; }

const nxrt_hle_entry *nxrt_hle_find(const char *name, int kind) {
    (void)kind;
    static struct { const char *k; int i; } *h;
    enum { HN = 4096 };
    if (!h) {
        void *t = calloc(HN, sizeof *h);
        for (unsigned i = 0; i < nxrt_hle_count; i++) {
            uint32_t v = 2166136261u;
            for (const char *c = nxrt_hle_table[i].name; *c; c++) v = (v ^ (uint8_t)*c) * 16777619u;
            __typeof__(h) e = (__typeof__(h))t + (v & (HN - 1));
            while (e->k) { e++; if (e == (__typeof__(h))t + HN) e = t; }
            e->k = nxrt_hle_table[i].name;
            e->i = (int)i;
        }
        h = t;
    }
    uint32_t v = 2166136261u;
    for (const char *c = name; *c; c++) v = (v ^ (uint8_t)*c) * 16777619u;
    for (uint32_t k = v & (HN - 1);; k = (k + 1) & (HN - 1)) {
        if (!h[k].k) return NULL;
        if (!strcmp(h[k].k, name)) return &nxrt_hle_table[h[k].i];
    }
}

uint64_t nxrt_token_of(const char *name) {
    const nxrt_hle_entry *e = nxrt_hle_find(name, 0);
    return e ? swr_nvn_slot_addr((unsigned)(e - nxrt_hle_table)) : 0;
}

void nxrt_stub_log(const char *name, const char *file, uint8_t *seen, const NxwGuestCpu *cpu) {
    if (*seen) return;
    *seen = 1;
    LOG("[RED] NVN stub called: %s (%s), from %#llx", name, file, (unsigned long long)cpu->x[30]);
}

enum { MAX_HOOKS = 8 };
static int (*g_hook[MAX_HOOKS])(void *, int, void *);
static int g_nhook;
static void (*g_prep[MAX_HOOKS])(void *, size_t);
static int g_nprep;
static int (*g_wp)(void *);

void dm_fault_hook_register(int (*fn)(void *, int, void *)) {
    if (g_nhook < MAX_HOOKS) g_hook[g_nhook++] = fn;
}
void dm_guest_write_prep_register(void (*fn)(void *, size_t)) {
    if (g_nprep < MAX_HOOKS) g_prep[g_nprep++] = fn;
}
void dm_fault_wp_register(int (*fn)(void *)) { g_wp = fn; }
int dm_fault_is_wp(void *a) { return g_wp && g_wp(a); }
void dm_guest_write_prepare(void *a, size_t n) {
    for (int i = 0; i < g_nprep; i++) g_prep[i](a, n);
}

static int ps5_nvn_fault_dispatch(void *a, int wr, void *ucv) {
    for (int i = 0; i < g_nhook; i++) {
        if (g_hook[i](a, wr, ucv)) return 1;
    }
    return 0;
}

static int ps5_nvn_guard_dispatch(void) {
    sigjmp_buf *jb = nvn_guard_cur_ps5;
    if (jb) {
        siglongjmp(*jb, 1);
    }
    return 0;
}

void nvn_host_init(void) {
    g_t0_ns = now_ns();
    orbitals_vm_register_nvn_fault_cb(ps5_nvn_fault_dispatch);
    orbitals_vm_register_nvn_guard_cb(ps5_nvn_guard_dispatch);
    orbitals_vm_install_fault_handlers();
}

void dm_gfx_shot_at(const char *path) {
    if (dm_gfx_ctl.shot_at) dm_gfx_ctl.shot_at(path);
}

uint64_t plat_now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}
uint64_t plat_realtime_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}
void plat_sleep_ns(uint64_t ns) {
    struct timespec t = {(time_t)(ns / 1000000000ULL), (long)(ns % 1000000000ULL)};
    while (nanosleep(&t, &t) && errno == EINTR) {}
}
void plat_yield(void) { sched_yield(); }

/* Switch 2 SDK Ounce detection & nvnDeviceGetInteger switch probe (identical to upstream) */
static uint64_t g_sdk_base, g_sdk_size;
void nvn_host_sdk(uint64_t base, uint64_t size) { g_sdk_base = base; g_sdk_size = size; }

int dm_sdk_ounce(void) {
    static int ounce = -1;
    if (ounce >= 0) return ounce;
    ounce = 0;
    const char *b = (const char *)(uintptr_t)g_sdk_base, *e = b + g_sdk_size;
    for (const char *q = b; q + 11 <= e; q++) {
        if (*q == 's' && !memcmp(q, "spec: Ounce", 11)) { ounce = 1; break; }
    }
    if (ounce) LOG("sdk: built for the Switch 2 (spec: Ounce)");
    return ounce;
}

int dm_sdk_nvn2_item(unsigned item, int *out) {
    static const uint8_t *table;
    static const uint32_t *cases;
    static unsigned last;
    static int found = -1;
    if (found < 0) {
        found = 0;
        const uint32_t *t = (const uint32_t *)(uintptr_t)g_sdk_base;
        size_t n = g_sdk_size / 4;
        for (size_t p = 8; p + 9 < n && !found; p++) {
            if (t[p] == 0x52801CE0) {
                const uint8_t *tb = NULL;
                const uint32_t *adr = NULL;
                int lim = -1, ldrb = 0, br = 0;
                for (size_t q = p - 8; q <= p + 8; q++) {
                    uint32_t w = t[q];
                    if ((w & 0xFFC0001F) == 0x7100001F) lim = (int)((w >> 10) & 0xFFF);
                    else if ((w & 0x9F000000) == 0x90000000 && (t[q + 1] & 0xFFC00000) == 0x91000000) {
                        int64_t pg = (int64_t)(((w >> 3) & 0x1FFFFC) | ((w >> 29) & 3));
                        if (pg & 0x100000) pg -= 0x200000;
                        tb = (const uint8_t *)(((uintptr_t)&t[q] & ~(uintptr_t)0xFFF) + (uintptr_t)(pg * 4096) + ((t[q + 1] >> 10) & 0xFFF));
                    } else if ((w & 0x9F000000) == 0x10000000) {
                        int64_t off = (int64_t)(((w >> 3) & 0x1FFFFC) | ((w >> 29) & 3));
                        if (off & 0x100000) off -= 0x200000;
                        adr = (const uint32_t *)((const char *)&t[q] + off);
                    } else if ((w & 0xFFE0FC00) == 0x38606800) ldrb = 1;
                    else if ((w & 0xFFFFFC1F) == 0xD61F0000) br = 1;
                }
                if (!tb || !adr || lim <= 1 || !ldrb || !br) continue;
                const char *ro = (const char *)(uintptr_t)g_sdk_base, *ro_end = ro + g_sdk_size;
                if ((const char *)tb < ro || (const char *)tb + lim >= ro_end) continue;
                table = tb;
                cases = adr;
                last = (unsigned)lim;
                found = 1;
            }
        }
        if (dm_sdk_ounce() && !found) LOG("[RED] sdk: NVN2's nvnDeviceGetInteger switch not found");
    }
    if (!found || item > last) return 0;
    const uint32_t *c = cases + table[item];
    if ((c[0] & 0xFFE0001F) != 0x52800000 || (c[1] & 0xFC000000) != 0x14000000) return 0;
    *out = (int)((c[0] >> 5) & 0xFFFF);
    return 1;
}
