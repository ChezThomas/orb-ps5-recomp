/*
 * orbitals-ps5-recomp — PS5 DMEM 64 KiB lazy demand-commit VM, race-free temp-VA
 * zeroing, unified SIGSEGV fault dispatcher, memory telemetry, and klog tee.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "orbitals_plat_ps5.h"

#include <ps5platform/context.h>
#include <ps5platform/heap.h>
#include <ps5platform/kernel.h>
#include <ps5platform/klog.h>
#include <ps5platform/libc.h>
#include <ps5platform/memory.h>
#include <ps5platform/shm.h>

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <pthread_np.h>
#include <setjmp.h>
#include <signal.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <ucontext.h>
#include <unistd.h>

extern int32_t sceUserServiceInitialize(const void *params);
extern int32_t sceUserServiceGetInitialUser(int32_t *user_id);

/* ---- Logging (klog + /data/orbitals-ps5/logs/orbitals_ps5.log tee) ---- */
static pthread_mutex_t g_log_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_log_fd = -1;

static void ps5_open_log_once(void) {
    pthread_mutex_lock(&g_log_mu);
    if (g_log_fd < 0) {
        (void)mkdir(ORBITALS_PS5_DATA_ROOT, 0777);
        (void)mkdir(ORBITALS_PS5_LOGS_DIR, 0777);
        g_log_fd = open(ORBITALS_PS5_KLOG_PATH, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0666);
    }
    pthread_mutex_unlock(&g_log_mu);
}

void orbitals_ps5_klog(const char *msg) {
    if (!msg || !*msg) return;
    (void)sceKernelDebugOutText(0, msg);
    ps5_open_log_once();
    pthread_mutex_lock(&g_log_mu);
    if (g_log_fd >= 0) {
        ssize_t w = write(g_log_fd, msg, strlen(msg));
        (void)w;
    }
    pthread_mutex_unlock(&g_log_mu);
}

void orbitals_ps5_klog_signal_safe(const char *msg) {
    if (!msg || !*msg) return;
    (void)sceKernelDebugOutText(0, msg);
    int fd = __atomic_load_n(&g_log_fd, __ATOMIC_RELAXED);
    if (fd >= 0) {
        size_t len = 0;
        while (msg[len] != '\0') ++len;
        ssize_t w = write(fd, msg, len);
        (void)w;
    }
}

/* ---- Per-user PS5 save isolation ---- */
int orbitals_ps5_user_save_dir(char *out, size_t cap) {
    if (!out || cap < 32) return 0;
    static int g_inited = 0;
    static int32_t g_uid = 0;
    if (!g_inited) {
        (void)sceUserServiceInitialize(NULL);
        int32_t uid = 0;
        if (sceUserServiceGetInitialUser(&uid) == 0 && uid != 0) {
            g_uid = uid;
        }
        g_inited = 1;
    }
    (void)mkdir(ORBITALS_PS5_DATA_ROOT, 0777);
    (void)mkdir(ORBITALS_PS5_SAVES_ROOT, 0777);
    if (g_uid != 0) {
        snprintf(out, cap, "%s/user_%08x", ORBITALS_PS5_SAVES_ROOT, (unsigned)g_uid);
    } else {
        snprintf(out, cap, "%s/user_default", ORBITALS_PS5_SAVES_ROOT);
    }
    (void)mkdir(out, 0777);
    return 1;
}

/* ---- Arena & Heap Telemetry ---- */
int orbitals_mem_avail_floor_ok(const OrbitalsPs5Arena *arena) {
    if (!arena) return 0;
    const uint32_t floor_mb = (arena->floor_mb > 0u) ? arena->floor_mb : ORBITALS_PS5_MEM_FLOOR_MB;
    const uint64_t floor_bytes = (uint64_t)floor_mb * 1024ULL * 1024ULL;
    return (arena->dmem_free_bytes >= floor_bytes) ? 1 : 0;
}

int orbitals_mem_query_arena(OrbitalsPs5Arena *out) {
    struct ps5_memory_stats stats;
    memset(&stats, 0, sizeof(stats));
    if (!out) return 0;
    *out = (OrbitalsPs5Arena){0};
    out->floor_mb = ORBITALS_PS5_MEM_FLOOR_MB;
    if (!ps5_memory_query(&stats)) return 0;
    out->dmem_total_bytes = stats.total_bytes;
    out->dmem_free_bytes = stats.free_bytes;
    out->dmem_largest_bytes = stats.largest_bytes;
    out->fmem_free_bytes = stats.flexible_bytes;
    out->free_ranges = (uint32_t)stats.free_ranges;
    out->floor_ok = orbitals_mem_avail_floor_ok(out);
    return 1;
}

int orbitals_mem_query_heap(OrbitalsPs5HeapInfo *out) {
    struct ps5_heap_stats hs;
    memset(&hs, 0, sizeof(hs));
    if (!out) return 0;
    ps5_heap_stats(&hs);
    out->mapped_bytes = (uint64_t)hs.mapped_bytes;
    out->peak_bytes = (uint64_t)hs.peak_bytes;
    out->in_use_bytes = (uint64_t)hs.in_use_bytes;
    out->libc_fallbacks = (uint64_t)hs.libc_fallbacks;
    out->arenas = (uint32_t)hs.arenas;
    out->segments = (uint32_t)hs.segments;
    return 1;
}

/* ---- Sparse 2-level page table covering [0, 512 GiB) with 16 KiB HW pages & 64 KiB DMEM units ---- */
#define ORB_PG_16K ((uint64_t)ORBITALS_PS5_PAGE_SIZE)
#define ORB_UNIT_64K ((uint64_t)ORBITALS_PS5_DIRECT_UNIT)
#define ORB_BLOCK_2M (2ULL << 20)
#define ORB_L1_SLOTS 512u
#define ORB_L2_SLOTS 512u
#define ORB_PAGES_PER_BLOCK 128u  /* 2 MiB / 16 KiB = 128 hardware pages */
#define ORB_UNITS_PER_BLOCK 32u   /* 2 MiB / 64 KiB = 32 DMEM units */

#define ORB_ST_RESERVED 0u
#define ORB_ST_NONE     1u
#define ORB_ST_RO       2u
#define ORB_ST_RW       3u

#define ORB_HW_PROT_GPU (PS5_KERNEL_PROT_GPU_READ | PS5_KERNEL_PROT_GPU_WRITE)
#define ORB_HW_PROT_RW  (PS5_KERNEL_PROT_CPU_READ | PS5_KERNEL_PROT_CPU_WRITE | ORB_HW_PROT_GPU)
#define ORB_HW_PROT_RO  (PS5_KERNEL_PROT_CPU_READ | ORB_HW_PROT_GPU)

typedef struct OrbPageBlock {
    uint8_t state[ORB_PAGES_PER_BLOCK];
    int64_t dmem_off[ORB_UNITS_PER_BLOCK];
} OrbPageBlock;

typedef struct OrbL2Table {
    OrbPageBlock *blocks[ORB_L2_SLOTS];
} OrbL2Table;

typedef struct OrbReservedRange {
    uint64_t base;
    uint64_t size;
} OrbReservedRange;

#define ORB_MAX_RANGES 128

static OrbL2Table *g_pt_l1[ORB_L1_SLOTS];
static OrbReservedRange g_ranges[ORB_MAX_RANGES];
static volatile int g_range_count = 0;
static pthread_mutex_t g_vm_mu = PTHREAD_MUTEX_INITIALIZER;
static volatile uint32_t g_vm_owner_tid = 0u;
static volatile int g_sig_installed = 0;

static int (*volatile g_nvn_fault_cb)(void *addr, int is_write, void *ucv) = NULL;
static int (*volatile g_nvn_guard_cb)(void) = NULL;

extern void *plat_guard_get(void) __attribute__((weak));
extern void plat_guard_enter(void *rec) __attribute__((weak));
extern void crash_report(void *host_pc, void *fault_addr, int sig) __attribute__((weak));

static inline uint32_t cur_tid_u32(void) {
    static __thread uint32_t t = 0;
    if (!t) {
        int id = pthread_getthreadid_np();
        t = id ? (uint32_t)id : (uint32_t)(uintptr_t)pthread_self();
        if (!t) t = 1u;
    }
    return t;
}

static inline void vm_lock(void) {
    pthread_mutex_lock(&g_vm_mu);
    __atomic_store_n(&g_vm_owner_tid, cur_tid_u32(), __ATOMIC_RELEASE);
}

static inline void vm_unlock(void) {
    __atomic_store_n(&g_vm_owner_tid, 0u, __ATOMIC_RELEASE);
    pthread_mutex_unlock(&g_vm_mu);
}

static inline uint64_t align_down_u64(uint64_t v, uint64_t a) { return v & ~(a - 1ULL); }
static inline uint64_t align_up_u64(uint64_t v, uint64_t a) { return (v + a - 1ULL) & ~(a - 1ULL); }

static int64_t dmem_pool_limit(void) {
    static int64_t cached = 0;
    int64_t v = __atomic_load_n(&cached, __ATOMIC_RELAXED);
    if (v <= 0) {
        v = sceKernelGetDirectMemorySize();
        if (v > 0) __atomic_store_n(&cached, v, __ATOMIC_RELAXED);
    }
    return v;
}

static OrbReservedRange *find_range_locked(uint64_t addr) {
    int n = __atomic_load_n(&g_range_count, __ATOMIC_ACQUIRE);
    for (int i = 0; i < n; ++i) {
        if (addr >= g_ranges[i].base && addr < g_ranges[i].base + g_ranges[i].size) {
            return &g_ranges[i];
        }
    }
    return NULL;
}

static int range_overlaps_locked(uint64_t base, uint64_t size) {
    uint64_t end = base + size;
    int n = __atomic_load_n(&g_range_count, __ATOMIC_ACQUIRE);
    for (int i = 0; i < n; ++i) {
        uint64_t r0 = g_ranges[i].base;
        uint64_t r1 = r0 + g_ranges[i].size;
        if (base < r1 && end > r0) return 1;
    }
    return 0;
}

static OrbPageBlock *pt_get_block_locked(uint64_t addr, int create) {
    if (addr >= ORBITALS_PS5_GUEST_VA_LIMIT) return NULL;
    uint32_t l1 = (uint32_t)((addr >> 30) & (ORB_L1_SLOTS - 1u));
    uint32_t l2 = (uint32_t)((addr >> 21) & (ORB_L2_SLOTS - 1u));
    OrbL2Table *t2 = g_pt_l1[l1];
    if (!t2) {
        if (!create) return NULL;
        t2 = (OrbL2Table *)calloc(1, sizeof(*t2));
        if (!t2) return NULL;
        g_pt_l1[l1] = t2;
    }
    OrbPageBlock *blk = t2->blocks[l2];
    if (!blk && create) {
        blk = (OrbPageBlock *)calloc(1, sizeof(*blk));
        if (!blk) return NULL;
        for (uint32_t u = 0; u < ORB_UNITS_PER_BLOCK; ++u) blk->dmem_off[u] = -1;
        t2->blocks[l2] = blk;
    }
    return blk;
}

static inline int hw_prot_for_state(uint8_t st) {
    if (st >= ORB_ST_RW) return ORB_HW_PROT_RW;
    if (st == ORB_ST_RO) return ORB_HW_PROT_RO;
    return 0;
}

static void sync_hw_prot_locked(uint64_t lo, uint64_t hi) {
    uint64_t cur = align_down_u64(lo, ORB_PG_16K);
    uint64_t end = align_up_u64(hi, ORB_PG_16K);
    while (cur < end) {
        OrbPageBlock *blk = pt_get_block_locked(cur, 0);
        uint32_t unit_idx = (uint32_t)((cur >> 16) & (ORB_UNITS_PER_BLOCK - 1u));
        if (!blk || blk->dmem_off[unit_idx] < 0) {
            cur = align_down_u64(cur, ORB_UNIT_64K) + ORB_UNIT_64K;
            continue;
        }
        uint32_t hp = (uint32_t)((cur >> 14) & (ORB_PAGES_PER_BLOCK - 1u));
        int prot = hw_prot_for_state(blk->state[hp]);
        uint64_t run_end = cur + ORB_PG_16K;
        while (run_end < end) {
            OrbPageBlock *nblk = pt_get_block_locked(run_end, 0);
            uint32_t nunit = (uint32_t)((run_end >> 16) & (ORB_UNITS_PER_BLOCK - 1u));
            if (!nblk || nblk->dmem_off[nunit] < 0) break;
            uint32_t nhp = (uint32_t)((run_end >> 14) & (ORB_PAGES_PER_BLOCK - 1u));
            if (hw_prot_for_state(nblk->state[nhp]) != prot) break;
            run_end += ORB_PG_16K;
        }
        (void)sceKernelMprotect((void *)(uintptr_t)cur, (size_t)(run_end - cur), prot);
        cur = run_end;
    }
}

/* Golden Rule 2.2: Race-free zeroing via private temporary VA BEFORE mapping at shared unit_addr. */
static int ensure_unit_backed_locked(uint64_t unit_addr, OrbPageBlock *blk) {
    uint32_t unit_idx = (uint32_t)((unit_addr >> 16) & (ORB_UNITS_PER_BLOCK - 1u));
    if (blk->dmem_off[unit_idx] >= 0) return 1;
    int64_t limit = dmem_pool_limit();
    if (limit <= 0) return 0;

    int64_t phys = 0;
    int32_t rc = sceKernelAllocateDirectMemory(
        0, limit, (size_t)ORB_UNIT_64K, (size_t)ORB_UNIT_64K,
        PS5_KERNEL_DIRECT_TYPE_CPU, &phys
    );
    if (rc != 0) return 0;

    void *tmp = NULL;
    rc = sceKernelMapDirectMemory(
        &tmp, (size_t)ORB_UNIT_64K,
        PS5_KERNEL_PROT_CPU_READ | PS5_KERNEL_PROT_CPU_WRITE,
        0, phys, (size_t)ORB_UNIT_64K
    );
    if (rc != 0 || tmp == NULL) {
        (void)sceKernelReleaseDirectMemory(phys, (size_t)ORB_UNIT_64K);
        return 0;
    }
    memset(tmp, 0, (size_t)ORB_UNIT_64K);
    (void)sceKernelMunmap(tmp, (size_t)ORB_UNIT_64K);

    uint32_t hp0 = unit_idx << 2;
    int prot0 = hw_prot_for_state(blk->state[hp0]);
    int uniform = 1;
    for (uint32_t k = 1u; k < 4u; ++k) {
        if (hw_prot_for_state(blk->state[hp0 + k]) != prot0) {
            uniform = 0;
            break;
        }
    }
    int map_prot = uniform ? prot0 : 0;

    void *va = (void *)(uintptr_t)unit_addr;
    rc = sceKernelMapDirectMemory(
        &va, (size_t)ORB_UNIT_64K, map_prot, PS5_KERNEL_MAP_FIXED,
        phys, (size_t)ORB_UNIT_64K
    );
    if (rc != 0 || (uint64_t)(uintptr_t)va != unit_addr) {
        (void)sceKernelReleaseDirectMemory(phys, (size_t)ORB_UNIT_64K);
        return 0;
    }
    blk->dmem_off[unit_idx] = phys;
    if (!uniform) {
        sync_hw_prot_locked(unit_addr, unit_addr + ORB_UNIT_64K);
    }
    return 1;
}

static void setup_alt_sigstack(void) {
    static char s_altstack[128 * 1024];
    stack_t ss;
    ss.ss_sp = s_altstack;
    ss.ss_size = sizeof(s_altstack);
    ss.ss_flags = 0;
    (void)sigaltstack(&ss, NULL);
}

static void ps5_unified_fault_handler(int sig, siginfo_t *si, void *ucv) {
    uint64_t fault_addr = si ? (uint64_t)(uintptr_t)si->si_addr : 0ULL;
    ucontext_t *uc = (ucontext_t *)ucv;
    uint64_t rip = uc ? (uint64_t)uc->uc_mcontext.mc_rip : 0ULL;
    uint64_t mc_err = uc ? (uint64_t)uc->uc_mcontext.mc_err : 0ULL;
    int is_write = ((mc_err & 2ULL) != 0ULL) ? 1 : 0;

    static __thread uint64_t tl_last_addr = 0ULL;
    static __thread uint32_t tl_repeat = 0u;

    if (sig == SIGSEGV || sig == SIGBUS) {
        if (fault_addr == tl_last_addr) {
            ++tl_repeat;
        } else {
            tl_last_addr = fault_addr;
            tl_repeat = 0u;
        }

        /* 1) Lazy DMEM demand-commit FIRST (Golden Rule 2.1). */
        if (fault_addr < ORBITALS_PS5_GUEST_VA_LIMIT && tl_repeat < 4u &&
            __atomic_load_n(&g_vm_owner_tid, __ATOMIC_ACQUIRE) != cur_tid_u32()) {
            int handled = 0;
            vm_lock();
            if (find_range_locked(fault_addr) != NULL) {
                OrbPageBlock *blk = pt_get_block_locked(fault_addr, 0);
                if (blk) {
                    uint32_t hp = (uint32_t)((fault_addr >> 14) & (ORB_PAGES_PER_BLOCK - 1u));
                    uint8_t st = blk->state[hp];
                    int want_ok = is_write ? (st >= ORB_ST_RW) : (st >= ORB_ST_RO);
                    if (want_ok) {
                        uint64_t u_addr = align_down_u64(fault_addr, ORB_UNIT_64K);
                        uint32_t u_idx = (uint32_t)((u_addr >> 16) & (ORB_UNITS_PER_BLOCK - 1u));
                        if (blk->dmem_off[u_idx] < 0) {
                            if (ensure_unit_backed_locked(u_addr, blk)) {
                                handled = 1;
                            }
                        } else if (tl_repeat == 0u) {
                            sync_hw_prot_locked(u_addr, u_addr + ORB_UNIT_64K);
                            handled = 1;
                        }
                    }
                }
            }
            vm_unlock();
            if (handled) return;
        }

        /* 2) NVN write-protect dirty tracker (nvn_dirty.c). */
        int (*ncb)(void *, int, void *) = __atomic_load_n(&g_nvn_fault_cb, __ATOMIC_ACQUIRE);
        if (ncb && ncb((void *)(uintptr_t)fault_addr, is_write, ucv)) {
            return;
        }

        /* 3) NVN guarded read recovery (NVN_GUARDED -> siglongjmp). */
        int (*gcb)(void) = __atomic_load_n(&g_nvn_guard_cb, __ATOMIC_ACQUIRE);
        if (gcb && gcb()) {
            return; /* unreachable if siglongjmp succeeded */
        }
    }

    /* 4) SwitchRecomp runtime driver crash recovery guard (plat_guard_get). */
    if (plat_guard_get != NULL) {
        sigjmp_buf *jb = (sigjmp_buf *)plat_guard_get();
        if (jb != NULL) {
            if (plat_guard_enter != NULL) plat_guard_enter(NULL);
            siglongjmp(*jb, 1);
        }
    }

    char msg[224];
    snprintf(
        msg, sizeof(msg),
        "[orbitals-ps5] FATAL signal=%d addr=0x%llx rip=0x%llx (rel=0x%llx) err=0x%llx\n",
        sig,
        (unsigned long long)fault_addr,
        (unsigned long long)rip,
        (unsigned long long)(rip >= 0x400000ULL ? (rip - 0x400000ULL) : rip),
        (unsigned long long)mc_err
    );
    orbitals_ps5_klog_signal_safe(msg);
    if (crash_report != NULL) {
        crash_report((void *)(uintptr_t)rip, (void *)(uintptr_t)fault_addr, sig);
    }
    _exit(128 + sig);
}

void orbitals_vm_install_fault_handlers(void) {
    int expected = 0;
    if (!__atomic_compare_exchange_n(&g_sig_installed, &expected, 1, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return;
    }
    setup_alt_sigstack();
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_sigaction = ps5_unified_fault_handler;
    sa.sa_flags = SA_SIGINFO | SA_ONSTACK | SA_NODEFER;
    sigemptyset(&sa.sa_mask);
    (void)sigaction(SIGSEGV, &sa, NULL);
    (void)sigaction(SIGBUS, &sa, NULL);
    (void)sigaction(SIGILL, &sa, NULL);
    (void)sigaction(SIGFPE, &sa, NULL);
    (void)sigaction(SIGABRT, &sa, NULL);
}

void orbitals_vm_register_nvn_fault_cb(int (*cb)(void *addr, int is_write, void *ucv)) {
    __atomic_store_n(&g_nvn_fault_cb, cb, __ATOMIC_RELEASE);
}

void orbitals_vm_register_nvn_guard_cb(int (*cb)(void)) {
    __atomic_store_n(&g_nvn_guard_cb, cb, __ATOMIC_RELEASE);
}

/* Empirically verified free VA windows on PS5 FW 13.59 (avoiding eboot [0,1)G,
 * OS/PRXs [2,12)G including RADV 32-bit [8,12)G, stack/PRXs [28,64)G,
 * libps5platform heap [128,144)G, and RADV device memory [256,512)G):
 *   W1: [  1,   2) GiB — guest NSO code (rtld/main/subsdk0/sdk at 0x40000000)
 *   W2: [ 12,  28) GiB — guest Switch 2 heap region (HEAP_BASE=0x300000000)
 *   W3: [144, 256) GiB — guest 64 GiB alias + 4 GiB stack + 16 GiB kernel
 * PS5 kernel caps each sceKernelReserveVirtualRange / ps5_vrange_reserve_at at 16 GiB. */
#define ORB_VRANGE_PIECE (16ULL << 30)

typedef struct OrbWin {
    uint64_t lo;
    uint64_t hi;
} OrbWin;

static const OrbWin k_ps5_identity_windows[] = {
    {   1ULL << 30,   2ULL << 30 },
    {  64ULL << 30,  80ULL << 30 },
    { 144ULL << 30, 256ULL << 30 },
};

static int reserve_contiguous_locked(uint64_t a0, uint64_t sz) {
    int cnt = __atomic_load_n(&g_range_count, __ATOMIC_RELAXED);
    if (cnt >= ORB_MAX_RANGES || range_overlaps_locked(a0, sz)) return 0;

    uint64_t cur = a0;
    uint64_t end = a0 + sz;
    while (cur < end) {
        uint64_t chunk = end - cur;
        if (chunk > ORB_VRANGE_PIECE) chunk = ORB_VRANGE_PIECE;
        int r = ps5_vrange_reserve_at((void *)(uintptr_t)cur, (size_t)chunk);
        if (r != 0) {
            char msg[160];
            snprintf(
                msg, sizeof msg,
                "[orbitals-ps5] vrange_reserve_at(0x%llx, %llu MiB) failed rc=%d (0x%x)\n",
                (unsigned long long)cur,
                (unsigned long long)(chunk >> 20),
                r, (unsigned)r
            );
            orbitals_ps5_klog(msg);
            for (uint64_t back = a0; back < cur; ) {
                uint64_t bchunk = cur - back;
                if (bchunk > ORB_VRANGE_PIECE) bchunk = ORB_VRANGE_PIECE;
                (void)ps5_vrange_release((void *)(uintptr_t)back, (size_t)bchunk);
                back += bchunk;
            }
            return 0;
        }
        cur += chunk;
    }
    g_ranges[cnt].base = a0;
    g_ranges[cnt].size = sz;
    __atomic_store_n(&g_range_count, cnt + 1, __ATOMIC_RELEASE);
    return 1;
}

int orbitals_vm_reserve_identity(uint64_t base, uint64_t size) {
    if (size == 0 || base + size < base || base + size > ORBITALS_PS5_GUEST_VA_LIMIT) return 0;
    uint64_t a0 = align_down_u64(base, ORB_UNIT_64K);
    uint64_t a1 = align_up_u64(base + size, ORB_UNIT_64K);

    vm_lock();
    int ok = 1;
    int reserved_any = 0;
    for (size_t i = 0; i < sizeof(k_ps5_identity_windows) / sizeof(k_ps5_identity_windows[0]); ++i) {
        uint64_t lo = k_ps5_identity_windows[i].lo;
        uint64_t hi = k_ps5_identity_windows[i].hi;
        if (lo < a0) lo = a0;
        if (hi > a1) hi = a1;
        if (lo >= hi) continue;
        if (!reserve_contiguous_locked(lo, hi - lo)) {
            ok = 0;
            break;
        }
        reserved_any = 1;
    }
    if (!reserved_any && ok) {
        ok = reserve_contiguous_locked(a0, a1 - a0);
    }
    vm_unlock();

    if (ok) {
        char msg[192];
        snprintf(
            msg, sizeof msg,
            "[orbitals-ps5] identity VA reserved: [1,2)G + [64,80)G + [144,256)G (129 GiB total)\n"
        );
        orbitals_ps5_klog(msg);
        orbitals_vm_install_fault_handlers();
    }
    return ok;
}

void *orbitals_vm_reserve_any(uint64_t size) {
    if (size == 0) return NULL;
    uint64_t sz = align_up_u64(size, ORB_UNIT_64K);
    vm_lock();
    int cnt = __atomic_load_n(&g_range_count, __ATOMIC_RELAXED);
    if (cnt >= ORB_MAX_RANGES) {
        vm_unlock();
        return NULL;
    }
    void *va = NULL;
    int32_t rc = sceKernelReserveVirtualRange(&va, (size_t)sz, 0, (size_t)ORB_UNIT_64K);
    if (rc != 0 || va == NULL || (uint64_t)(uintptr_t)va + sz > ORBITALS_PS5_GUEST_VA_LIMIT) {
        if (rc == 0 && va != NULL) (void)sceKernelMunmap(va, (size_t)sz);
        vm_unlock();
        return NULL;
    }
    g_ranges[cnt].base = (uint64_t)(uintptr_t)va;
    g_ranges[cnt].size = sz;
    __atomic_store_n(&g_range_count, cnt + 1, __ATOMIC_RELEASE);
    vm_unlock();

    orbitals_vm_install_fault_handlers();
    return va;
}

int orbitals_vm_commit(void *addr_p, uint64_t size) {
    uint64_t addr = (uint64_t)(uintptr_t)addr_p;
    if (size == 0) return 0;
    if (addr + size < addr || addr + size > ORBITALS_PS5_GUEST_VA_LIMIT) return -1;

    vm_lock();
    OrbReservedRange *r = find_range_locked(addr);
    if (!r || addr + size > r->base + r->size) {
        vm_unlock();
        return -1;
    }
    uint64_t p0 = align_down_u64(addr, ORB_PG_16K);
    uint64_t p1 = align_up_u64(addr + size, ORB_PG_16K);
    for (uint64_t p = p0; p < p1; p += ORB_PG_16K) {
        OrbPageBlock *blk = pt_get_block_locked(p, 1);
        if (!blk) {
            vm_unlock();
            return -1;
        }
        uint32_t hp = (uint32_t)((p >> 14) & (ORB_PAGES_PER_BLOCK - 1u));
        blk->state[hp] = ORB_ST_RW;
    }
    sync_hw_prot_locked(p0, p1);
    vm_unlock();
    return 0;
}

int orbitals_vm_decommit(void *addr_p, uint64_t size) {
    uint64_t addr = (uint64_t)(uintptr_t)addr_p;
    if (size == 0) return 0;
    if (addr + size < addr || addr + size > ORBITALS_PS5_GUEST_VA_LIMIT) return -1;

    vm_lock();
    OrbReservedRange *r = find_range_locked(addr);
    if (!r || addr + size > r->base + r->size) {
        vm_unlock();
        return -1;
    }
    uint64_t p0 = align_down_u64(addr, ORB_PG_16K);
    uint64_t p1 = align_up_u64(addr + size, ORB_PG_16K);
    for (uint64_t p = p0; p < p1; p += ORB_PG_16K) {
        OrbPageBlock *blk = pt_get_block_locked(p, 0);
        if (blk) {
            uint32_t hp = (uint32_t)((p >> 14) & (ORB_PAGES_PER_BLOCK - 1u));
            blk->state[hp] = ORB_ST_RESERVED;
        }
    }
    uint64_t u0 = align_down_u64(p0, ORB_UNIT_64K);
    uint64_t u1 = align_up_u64(p1, ORB_UNIT_64K);
    for (uint64_t u = u0; u < u1; u += ORB_UNIT_64K) {
        OrbPageBlock *blk = pt_get_block_locked(u, 0);
        if (!blk) continue;
        uint32_t u_idx = (uint32_t)((u >> 16) & (ORB_UNITS_PER_BLOCK - 1u));
        int64_t phys = blk->dmem_off[u_idx];
        if (phys < 0) continue;
        uint32_t hp0 = u_idx << 2;
        int all_res = 1;
        for (uint32_t k = 0; k < 4u; ++k) {
            if (blk->state[hp0 + k] != ORB_ST_RESERVED) { all_res = 0; break; }
        }
        if (all_res) {
            void *va = (void *)(uintptr_t)u;
            (void)sceKernelMunmap(va, (size_t)ORB_UNIT_64K);
            (void)sceKernelReleaseDirectMemory(phys, (size_t)ORB_UNIT_64K);
            blk->dmem_off[u_idx] = -1;
            void *re_va = (void *)(uintptr_t)u;
            int32_t rrc = sceKernelReserveVirtualRange(&re_va, (size_t)ORB_UNIT_64K, 0, (size_t)ORB_UNIT_64K);
            if (rrc == 0 && (uint64_t)(uintptr_t)re_va != u && re_va != NULL) {
                (void)sceKernelMunmap(re_va, (size_t)ORB_UNIT_64K);
            }
        } else {
            uint64_t z0 = (u > p0) ? u : p0;
            uint64_t z1 = (u + ORB_UNIT_64K < p1) ? (u + ORB_UNIT_64K) : p1;
            if (z0 < z1) {
                (void)sceKernelMprotect((void *)(uintptr_t)z0, (size_t)(z1 - z0), ORB_HW_PROT_RW);
                memset((void *)(uintptr_t)z0, 0, (size_t)(z1 - z0));
                sync_hw_prot_locked(z0, z1);
            }
        }
    }
    vm_unlock();
    return 0;
}

int orbitals_vm_protect(void *addr_p, uint64_t size, int prot_flags) {
    uint64_t addr = (uint64_t)(uintptr_t)addr_p;
    if (size == 0) return 0;
    uint8_t st = (prot_flags == 0) ? ORB_ST_NONE : (prot_flags == 1) ? ORB_ST_RO : ORB_ST_RW;

    vm_lock();
    OrbReservedRange *r = find_range_locked(addr);
    if (!r || addr + size < addr || addr + size > r->base + r->size) {
        vm_unlock();
        uint64_t hw0 = align_down_u64(addr, ORB_PG_16K);
        uint64_t hw1 = align_up_u64(addr + size, ORB_PG_16K);
        int hp = hw_prot_for_state(st);
        return (sceKernelMprotect((void *)(uintptr_t)hw0, (size_t)(hw1 - hw0), hp) == 0) ? 0 : -1;
    }
    uint64_t p0 = align_down_u64(addr, ORB_PG_16K);
    uint64_t p1 = align_up_u64(addr + size, ORB_PG_16K);
    for (uint64_t p = p0; p < p1; p += ORB_PG_16K) {
        OrbPageBlock *blk = pt_get_block_locked(p, st >= ORB_ST_RO ? 1 : 0);
        if (!blk) {
            if (st >= ORB_ST_RO) { vm_unlock(); return -1; }
            continue;
        }
        uint32_t hp = (uint32_t)((p >> 14) & (ORB_PAGES_PER_BLOCK - 1u));
        if (blk->state[hp] == ORB_ST_RESERVED && st < ORB_ST_RO) continue;
        blk->state[hp] = st;
    }
    sync_hw_prot_locked(p0, p1);
    vm_unlock();
    return 0;
}

int orbitals_vm_is_committed_range(uint64_t addr, uint64_t size) {
    if (size == 0 || addr >= ORBITALS_PS5_GUEST_VA_LIMIT || addr + size < addr) return 0;
    vm_lock();
    OrbReservedRange *r = find_range_locked(addr);
    if (!r || addr + size > r->base + r->size) {
        vm_unlock();
        return 0;
    }
    uint64_t p0 = align_down_u64(addr, ORB_PG_16K);
    uint64_t p1 = align_up_u64(addr + size, ORB_PG_16K);
    for (uint64_t p = p0; p < p1; p += ORB_PG_16K) {
        OrbPageBlock *blk = pt_get_block_locked(p, 0);
        if (!blk) {
            vm_unlock();
            return 0;
        }
        uint32_t hp = (uint32_t)((p >> 14) & (ORB_PAGES_PER_BLOCK - 1u));
        if (blk->state[hp] < ORB_ST_RO) {
            vm_unlock();
            return 0;
        }
    }
    vm_unlock();
    return 1;
}

int orbitals_vm_back_range(uint64_t addr, uint64_t size, int require_rw) {
    if (size == 0 || addr >= ORBITALS_PS5_GUEST_VA_LIMIT) return 1;
    if (addr + size < addr) return 0;
    vm_lock();
    OrbReservedRange *r = find_range_locked(addr);
    if (!r) { vm_unlock(); return 1; }
    uint64_t end = addr + size;
    if (end > r->base + r->size) end = r->base + r->size;
    uint64_t u0 = align_down_u64(addr, ORB_UNIT_64K);
    uint64_t u1 = align_up_u64(end, ORB_UNIT_64K);
    for (uint64_t u = u0; u < u1; u += ORB_UNIT_64K) {
        OrbPageBlock *blk = pt_get_block_locked(u, 0);
        if (!blk) continue;
        uint32_t u_idx = (uint32_t)((u >> 16) & (ORB_UNITS_PER_BLOCK - 1u));
        if (blk->dmem_off[u_idx] >= 0) continue;
        uint32_t hp0 = u_idx << 2;
        int need = 0;
        for (uint32_t k = 0; k < 4u; ++k) {
            uint8_t s = blk->state[hp0 + k];
            if (require_rw ? (s >= ORB_ST_RW) : (s >= ORB_ST_RO)) { need = 1; break; }
        }
        if (need && !ensure_unit_backed_locked(u, blk)) {
            vm_unlock();
            return 0;
        }
    }
    vm_unlock();
    return 1;
}

int orbitals_vm_query_state(uint64_t addr, uint64_t *region_base, uint64_t *region_size) {
    uint64_t p0 = align_down_u64(addr, ORB_PG_16K);
    if (p0 >= ORBITALS_PS5_GUEST_VA_LIMIT) {
        if (region_base) *region_base = p0;
        if (region_size) *region_size = ORB_PG_16K;
        return 0;
    }
    vm_lock();
    OrbReservedRange *r = find_range_locked(p0);
    if (!r) {
        vm_unlock();
        if (region_base) *region_base = p0;
        if (region_size) *region_size = ORB_PG_16K;
        return 0;
    }
    uint64_t lim = r->base + r->size;
    if (lim > p0 + (64ULL << 20)) lim = p0 + (64ULL << 20); /* cap scan per query at 64 MiB */

    OrbPageBlock *blk0 = pt_get_block_locked(p0, 0);
    uint8_t s0 = blk0 ? blk0->state[(p0 >> 14) & (ORB_PAGES_PER_BLOCK - 1u)] : ORB_ST_RESERVED;
    int cat0 = (s0 >= ORB_ST_RW) ? 3 : (s0 == ORB_ST_RO) ? 2 : 1;

    uint64_t cur = p0 + ORB_PG_16K;
    while (cur < lim) {
        OrbPageBlock *blk = pt_get_block_locked(cur, 0);
        if (!blk) {
            if (cat0 != 1) break;
            uint64_t next_b = align_down_u64(cur, ORB_BLOCK_2M) + ORB_BLOCK_2M;
            cur = (next_b < lim) ? next_b : lim;
            continue;
        }
        uint8_t s = blk->state[(cur >> 14) & (ORB_PAGES_PER_BLOCK - 1u)];
        int cat = (s >= ORB_ST_RW) ? 3 : (s == ORB_ST_RO) ? 2 : 1;
        if (cat != cat0) break;
        cur += ORB_PG_16K;
    }
    vm_unlock();
    if (region_base) *region_base = p0;
    if (region_size) *region_size = cur - p0;
    return cat0;
}
