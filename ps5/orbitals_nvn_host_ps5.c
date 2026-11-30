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
#include <pthread.h>
#include <sched.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdatomic.h>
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

static inline uint64_t ps5_monotonic_raw_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}

typedef struct {
    uint64_t before;
    uint64_t after;
    uint64_t ns;
} Ps5TscPair;

static Ps5TscPair ps5_tsc_sample_pair(void) {
    Ps5TscPair best = {0, 0, 0};
    for (int i = 0; i < 8; i++) {
        uint64_t a = __builtin_ia32_rdtsc();
        uint64_t n = ps5_monotonic_raw_ns();
        uint64_t b = __builtin_ia32_rdtsc();
        if (i == 0 || (b - a) < (best.after - best.before)) {
            best.before = a;
            best.after = b;
            best.ns = n;
        }
    }
    return best;
}

static Ps5TscPair g_tsc_start;
static _Atomic int g_tsc_state = 0; /* 0=calibrating, 1=active, -1=disabled/fallback */
static uint64_t g_tsc_ns0 = 0;
static uint64_t g_tsc_base = 0;
static uint64_t g_tsc_mult = 0; /* ns = g_tsc_ns0 + ((tsc - g_tsc_base) * g_tsc_mult) >> 32 */
static pthread_mutex_t g_tsc_mu = PTHREAD_MUTEX_INITIALIZER;

__attribute__((constructor(103))) static void ps5_tsc_clock_init(void) {
    const char *e = getenv("ORBITALS_PS5_TSC");
    if (e && *e == '0') {
        atomic_store_explicit(&g_tsc_state, -1, memory_order_release);
        return;
    }
    g_tsc_start = ps5_tsc_sample_pair();
}

static void ps5_tsc_calibrate_locked(void) {
    if (atomic_load_explicit(&g_tsc_state, memory_order_relaxed) != 0) return;
    const char *e = getenv("ORBITALS_PS5_TSC");
    if (e && *e == '0') {
        atomic_store_explicit(&g_tsc_state, -1, memory_order_release);
        return;
    }
    Ps5TscPair end = ps5_tsc_sample_pair();
    uint64_t ma = g_tsc_start.before + ((g_tsc_start.after - g_tsc_start.before) >> 1);
    uint64_t mb = end.before + ((end.after - end.before) >> 1);
    if (end.ns <= g_tsc_start.ns || mb <= ma) {
        atomic_store_explicit(&g_tsc_state, -1, memory_order_release);
        return;
    }
    uint64_t dns = end.ns - g_tsc_start.ns;
    double hz = (double)(mb - ma) * 1e9 / (double)dns;
    if (hz < 1e8 || hz > 1e10) {
        atomic_store_explicit(&g_tsc_state, -1, memory_order_release);
        return;
    }
    Ps5TscPair anchor = ps5_tsc_sample_pair();
    g_tsc_ns0 = anchor.ns;
    g_tsc_base = anchor.before;
    g_tsc_mult = (uint64_t)(((unsigned __int128)1000000000ULL << 32) / (uint64_t)(hz + 0.5));
    atomic_store_explicit(&g_tsc_state, 1, memory_order_release);
    char msg[160];
    snprintf(msg, sizeof msg, "[orbitals-ps5] calibrated TSC clock: %.6f GHz over %.0f ms\n",
             hz / 1e9, (double)dns / 1e6);
    orbitals_ps5_klog(msg);
}

uint64_t plat_now_ns(void) {
    int st = atomic_load_explicit(&g_tsc_state, memory_order_acquire);
    if (__builtin_expect(st == 1, 1)) {
        int64_t d = (int64_t)(__builtin_ia32_rdtsc() - g_tsc_base);
        return g_tsc_ns0 + (uint64_t)(((unsigned __int128)(uint64_t)(d > 0 ? d : 0) * g_tsc_mult) >> 32);
    }
    uint64_t n = ps5_monotonic_raw_ns();
    if (st == 0 && g_tsc_start.ns != 0 && n > g_tsc_start.ns && (n - g_tsc_start.ns) >= 250000000ULL) {
        pthread_mutex_lock(&g_tsc_mu);
        ps5_tsc_calibrate_locked();
        pthread_mutex_unlock(&g_tsc_mu);
    }
    return n;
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
