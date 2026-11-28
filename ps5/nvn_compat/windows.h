/*
 * orbitals-ps5-recomp — PS5 FreeBSD Win32-compat shim for upstream runtime/nvn/.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef SWR_PS5_WINDOWS_H
#define SWR_PS5_WINDOWS_H

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <pthread_np.h>
#include <sched.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>
#include <wchar.h>

#include "orbitals_plat_ps5.h"

#ifdef __cplusplus
extern "C" {
#endif

extern void *vk_icdGetInstanceProcAddr(void *instance, const char *pName) __attribute__((weak));

#define WINAPI
#define CALLBACK
#define APIENTRY
#define __stdcall
#define __declspec(x)

typedef uint32_t DWORD;
typedef int32_t LONG;
typedef uint32_t ULONG;
typedef int BOOL;
typedef uint8_t BYTE;
typedef uint16_t WORD;
typedef int64_t LONGLONG;
typedef uint64_t ULONGLONG;
typedef uint64_t DWORD64;
typedef uintptr_t ULONG_PTR;
typedef uintptr_t SIZE_T;
typedef intptr_t LONG_PTR;
typedef void *PVOID;
typedef void *LPVOID;
typedef const void *LPCVOID;
typedef void *HANDLE;
typedef void *HMODULE;
typedef void *HINSTANCE;
typedef void *HWND;
typedef char CHAR;
typedef const char *LPCSTR;
typedef char *LPSTR;
typedef wchar_t WCHAR;
typedef const WCHAR *LPCWSTR;
typedef DWORD *LPDWORD;
typedef unsigned UINT;
typedef long HRESULT;
typedef uint64_t ULONG64;
typedef uint8_t UCHAR;
typedef UCHAR *PUCHAR;
typedef wchar_t *PWSTR;
typedef uint16_t USHORT;

#define TRUE 1
#define FALSE 0
#define INFINITE 0xFFFFFFFFu
#define WAIT_OBJECT_0 0u
#define WAIT_TIMEOUT 258u
#define WAIT_FAILED 0xFFFFFFFFu
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)

typedef union {
    struct { DWORD LowPart; LONG HighPart; };
    LONGLONG QuadPart;
} LARGE_INTEGER;

typedef struct { DWORD dwLowDateTime, dwHighDateTime; } FILETIME;
typedef struct { LONG left, top, right, bottom; } RECT;

/* ---- SRWLOCK & CONDITION_VARIABLE ---- */
typedef pthread_mutex_t SRWLOCK;
typedef SRWLOCK *PSRWLOCK;
#define SRWLOCK_INIT PTHREAD_MUTEX_INITIALIZER
static inline void InitializeSRWLock(SRWLOCK *l) { pthread_mutex_init(l, NULL); }
static inline void AcquireSRWLockExclusive(SRWLOCK *l) { pthread_mutex_lock(l); }
static inline void ReleaseSRWLockExclusive(SRWLOCK *l) { pthread_mutex_unlock(l); }
static inline BOOL TryAcquireSRWLockExclusive(SRWLOCK *l) { return pthread_mutex_trylock(l) == 0; }
static inline void AcquireSRWLockShared(SRWLOCK *l) { pthread_mutex_lock(l); }
static inline void ReleaseSRWLockShared(SRWLOCK *l) { pthread_mutex_unlock(l); }

typedef pthread_cond_t CONDITION_VARIABLE;
#define CONDITION_VARIABLE_INIT PTHREAD_COND_INITIALIZER
static inline void InitializeConditionVariable(CONDITION_VARIABLE *c) {
    pthread_cond_init(c, NULL);
}
static inline void WakeConditionVariable(CONDITION_VARIABLE *c) { pthread_cond_signal(c); }
static inline void WakeAllConditionVariable(CONDITION_VARIABLE *c) { pthread_cond_broadcast(c); }
static inline BOOL SleepConditionVariableSRW(CONDITION_VARIABLE *c, SRWLOCK *l, DWORD ms, ULONG flags) {
    (void)flags;
    if (ms == INFINITE) {
        pthread_cond_wait(c, l);
        return TRUE;
    }
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    t.tv_sec += (time_t)(ms / 1000u);
    t.tv_nsec += (long)(ms % 1000u) * 1000000L;
    if (t.tv_nsec >= 1000000000L) {
        t.tv_sec++;
        t.tv_nsec -= 1000000000L;
    }
    int r = pthread_cond_timedwait(c, l, &t);
    if (r == ETIMEDOUT) {
        errno = ETIMEDOUT;
        return FALSE;
    }
    return TRUE;
}
#define ERROR_TIMEOUT 1460

typedef struct {
    volatile int state;
    pthread_mutex_t m;
} INIT_ONCE;
#define INIT_ONCE_STATIC_INIT {0, PTHREAD_MUTEX_INITIALIZER}
typedef INIT_ONCE *PINIT_ONCE;
typedef BOOL (*PINIT_ONCE_FN)(INIT_ONCE *, PVOID, PVOID *);
static inline BOOL InitOnceExecuteOnce(INIT_ONCE *o, PINIT_ONCE_FN fn, PVOID p, PVOID *ctx) {
    if (__atomic_load_n(&o->state, __ATOMIC_ACQUIRE)) return TRUE;
    pthread_mutex_lock(&o->m);
    if (!o->state) {
        fn(o, p, ctx);
        __atomic_store_n(&o->state, 1, __ATOMIC_RELEASE);
    }
    pthread_mutex_unlock(&o->m);
    return TRUE;
}

/* ---- Interlocked ---- */
static inline LONG InterlockedIncrement(volatile LONG *p) { return __atomic_add_fetch(p, 1, __ATOMIC_SEQ_CST); }
static inline LONG InterlockedDecrement(volatile LONG *p) { return __atomic_sub_fetch(p, 1, __ATOMIC_SEQ_CST); }
static inline LONG InterlockedExchange(volatile LONG *p, LONG v) { return __atomic_exchange_n(p, v, __ATOMIC_SEQ_CST); }
static inline LONG InterlockedCompareExchange(volatile LONG *p, LONG x, LONG c) {
    __atomic_compare_exchange_n(p, &c, x, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    return c;
}
static inline LONG InterlockedExchangeAdd(volatile LONG *p, LONG v) { return __atomic_fetch_add(p, v, __ATOMIC_SEQ_CST); }
#define MemoryBarrier() __atomic_thread_fence(__ATOMIC_SEQ_CST)

/* ---- Time ---- */
static inline BOOL QueryPerformanceFrequency(LARGE_INTEGER *f) { f->QuadPart = 1000000000LL; return TRUE; }
static inline BOOL QueryPerformanceCounter(LARGE_INTEGER *c) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    c->QuadPart = (LONGLONG)t.tv_sec * 1000000000LL + t.tv_nsec;
    return TRUE;
}
static inline ULONGLONG GetTickCount64(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (ULONGLONG)t.tv_sec * 1000ULL + (ULONGLONG)(t.tv_nsec / 1000000L);
}
static inline DWORD GetTickCount(void) { return (DWORD)GetTickCount64(); }
static inline void GetSystemTimePreciseAsFileTime(FILETIME *f) {
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    uint64_t v = (uint64_t)t.tv_sec * 10000000ULL + (uint64_t)(t.tv_nsec / 100L) + 116444736000000000ULL;
    f->dwLowDateTime = (DWORD)v;
    f->dwHighDateTime = (DWORD)(v >> 32);
}
#define GetSystemTimeAsFileTime GetSystemTimePreciseAsFileTime
static inline void Sleep(DWORD ms) {
    struct timespec t = {(time_t)(ms / 1000u), (long)(ms % 1000u) * 1000000L};
    while (nanosleep(&t, &t) && errno == EINTR) {}
}
static inline BOOL SwitchToThread(void) { sched_yield(); return TRUE; }
static inline UINT timeBeginPeriod(UINT p) { (void)p; return 0; }

/* ---- Threads & Events ---- */
typedef struct swr_wh {
    int kind;
    pthread_t th;
    int joined;
    volatile int done;
    pthread_mutex_t m;
    pthread_cond_t c;
    int manual, set;
    int64_t due_ns;
    int fd;
} swr_wh;

typedef unsigned (__stdcall *swr_thread_fn)(void *);
typedef struct {
    swr_thread_fn fn;
    void *arg;
    swr_wh *owner;
} swr_ts;

static inline void *swr_thread_tramp_(void *p) {
    swr_ts s = *(swr_ts *)p;
    free(p);
    unsigned rc = s.fn(s.arg);
    if (s.owner) __atomic_store_n(&s.owner->done, 1, __ATOMIC_RELEASE);
    return (void *)(uintptr_t)rc;
}

static inline uintptr_t _beginthreadex(void *sec, unsigned stack, swr_thread_fn fn, void *arg, unsigned flags, unsigned *tid) {
    (void)sec;
    (void)flags;
    swr_wh *h = (swr_wh *)calloc(1, sizeof *h);
    if (!h) return 0;
    h->kind = 1;
    swr_ts *s = (swr_ts *)malloc(sizeof *s);
    if (!s) { free(h); return 0; }
    s->fn = fn;
    s->arg = arg;
    s->owner = h;
    pthread_attr_t a;
    pthread_attr_init(&a);
    size_t st = stack ? (size_t)stack : (size_t)ORBITALS_PS5_HOST_STACK_B;
    if (st < ORBITALS_PS5_MIN_STACK_B) st = ORBITALS_PS5_MIN_STACK_B;
    if (st > ORBITALS_PS5_GUEST_STACK_B) st = ORBITALS_PS5_GUEST_STACK_B;
    pthread_attr_setstacksize(&a, st);
    if (pthread_create(&h->th, &a, swr_thread_tramp_, s)) {
        pthread_attr_destroy(&a);
        free(s);
        free(h);
        return 0;
    }
    pthread_attr_destroy(&a);
    if (tid) *tid = 0;
    return (uintptr_t)h;
}

typedef DWORD (WINAPI *LPTHREAD_START_ROUTINE)(LPVOID);
static inline HANDLE CreateThread(void *sec, SIZE_T stack, LPTHREAD_START_ROUTINE fn, LPVOID arg, DWORD flags, LPDWORD tid) {
    return (HANDLE)_beginthreadex(sec, (unsigned)stack, (swr_thread_fn)(void *)fn, arg, flags, (unsigned *)tid);
}

static inline DWORD GetCurrentThreadId(void) {
    static __thread DWORD t_tid;
    if (!t_tid) {
        int tid = pthread_getthreadid_np();
        t_tid = tid ? (DWORD)tid : (DWORD)(uintptr_t)pthread_self();
        if (!t_tid) t_tid = 1u;
    }
    return t_tid;
}

static inline HANDLE GetCurrentThread(void) { return (HANDLE)0; }
static inline HANDLE GetCurrentProcess(void) { return (HANDLE)0; }
#define THREAD_PRIORITY_LOWEST -2
#define THREAD_PRIORITY_BELOW_NORMAL -1
#define THREAD_PRIORITY_NORMAL 0
#define THREAD_PRIORITY_ABOVE_NORMAL 1
#define THREAD_PRIORITY_HIGHEST 2
#define THREAD_PRIORITY_TIME_CRITICAL 15
extern int32_t scePthreadSetprio(pthread_t thread, int prio);
static inline BOOL SetThreadPriority(HANDLE h, int p) {
    pthread_t pt = pthread_self();
    if (h != NULL) {
        swr_wh *wh = (swr_wh *)h;
        if (wh->kind == 1) pt = wh->th;
    }
    int ps5_prio = 700;
    if (p >= THREAD_PRIORITY_TIME_CRITICAL) ps5_prio = 640;
    else if (p >= THREAD_PRIORITY_HIGHEST) ps5_prio = 655;
    else if (p >= THREAD_PRIORITY_ABOVE_NORMAL) ps5_prio = 665;
    else if (p <= THREAD_PRIORITY_LOWEST) ps5_prio = 750;
    else if (p <= THREAD_PRIORITY_BELOW_NORMAL) ps5_prio = 725;
    (void)scePthreadSetprio(pt, ps5_prio);
    return TRUE;
}
static inline HRESULT SetThreadDescription(HANDLE h, const WCHAR *n) { (void)h; (void)n; return 0; }

static inline HANDLE CreateEventW(void *sec, BOOL manual, BOOL init, const void *name) {
    (void)sec;
    (void)name;
    swr_wh *h = (swr_wh *)calloc(1, sizeof *h);
    if (!h) return NULL;
    h->kind = 2;
    h->manual = manual;
    h->set = init;
    pthread_mutex_init(&h->m, NULL);
    pthread_cond_init(&h->c, NULL);
    return h;
}
#define CreateEventA CreateEventW
static inline BOOL SetEvent(HANDLE e) {
    swr_wh *h = (swr_wh *)e;
    pthread_mutex_lock(&h->m);
    h->set = 1;
    pthread_cond_broadcast(&h->c);
    pthread_mutex_unlock(&h->m);
    return TRUE;
}
static inline BOOL ResetEvent(HANDLE e) {
    swr_wh *h = (swr_wh *)e;
    pthread_mutex_lock(&h->m);
    h->set = 0;
    pthread_mutex_unlock(&h->m);
    return TRUE;
}

static inline DWORD WaitForSingleObject(HANDLE o, DWORD ms) {
    swr_wh *h = (swr_wh *)o;
    if (!h) return WAIT_FAILED;
    if (h->kind == 1) {
        if (ms != INFINITE) {
            for (DWORD w = 0;; w++) {
                if (__atomic_load_n(&h->done, __ATOMIC_ACQUIRE)) {
                    if (!h->joined) { pthread_join(h->th, NULL); h->joined = 1; }
                    return WAIT_OBJECT_0;
                }
                if (w >= ms) return WAIT_TIMEOUT;
                Sleep(1);
            }
        }
        if (!h->joined) { pthread_join(h->th, NULL); h->joined = 1; }
        return WAIT_OBJECT_0;
    }
    if (h->kind == 4) {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        int64_t cur = (int64_t)now.tv_sec * 1000000000LL + now.tv_nsec;
        int64_t diff = h->due_ns - cur;
        if (diff > 0) {
            struct timespec rem = {(time_t)(diff / 1000000000LL), (long)(diff % 1000000000LL)};
            while (nanosleep(&rem, &rem) == -1 && errno == EINTR) {}
        }
        return WAIT_OBJECT_0;
    }
    pthread_mutex_lock(&h->m);
    if (ms == INFINITE) {
        while (!h->set) pthread_cond_wait(&h->c, &h->m);
    } else {
        struct timespec t;
        clock_gettime(CLOCK_REALTIME, &t);
        t.tv_sec += (time_t)(ms / 1000u);
        t.tv_nsec += (long)(ms % 1000u) * 1000000L;
        if (t.tv_nsec >= 1000000000L) { t.tv_sec++; t.tv_nsec -= 1000000000L; }
        while (!h->set) {
            if (pthread_cond_timedwait(&h->c, &h->m, &t) == ETIMEDOUT) break;
        }
    }
    int ok = h->set;
    if (ok && !h->manual) h->set = 0;
    pthread_mutex_unlock(&h->m);
    return ok ? WAIT_OBJECT_0 : WAIT_TIMEOUT;
}

static inline BOOL CloseHandle(HANDLE o) {
    swr_wh *h = (swr_wh *)o;
    if (!h || o == INVALID_HANDLE_VALUE) return FALSE;
    if (h->kind == 1) {
        if (!h->joined) pthread_detach(h->th);
        /* Note: detached thread may still write h->done on exit; intentionally keep tiny struct or only free when joined */
        if (h->joined) free(h);
    } else if (h->kind == 2) {
        pthread_mutex_destroy(&h->m);
        pthread_cond_destroy(&h->c);
        free(h);
    } else if (h->kind == 3) {
        close(h->fd);
        free(h);
    } else if (h->kind == 4) {
        free(h);
    }
    return TRUE;
}
static inline void ExitProcess(UINT c) { _exit((int)c); }

/* ---- Fiber/TLS ---- */
typedef void (*PFLS_CALLBACK_FUNCTION)(PVOID);
static inline DWORD FlsAlloc(PFLS_CALLBACK_FUNCTION f) {
    pthread_key_t k;
    if (pthread_key_create(&k, f)) return 0xFFFFFFFFu;
    return (DWORD)k;
}
static inline PVOID FlsGetValue(DWORD k) { return pthread_getspecific((pthread_key_t)k); }
static inline BOOL FlsSetValue(DWORD k, PVOID v) { return pthread_setspecific((pthread_key_t)k, v) == 0; }
#define TlsAlloc() FlsAlloc(NULL)
#define TlsGetValue FlsGetValue
#define TlsSetValue FlsSetValue

/* ---- Virtual Memory (PS5 DMEM sparse tracker — zero /proc/self/maps, 16 KiB native) ---- */
#define MEM_COMMIT 0x1000
#define MEM_RESERVE 0x2000
#define MEM_DECOMMIT 0x4000
#define MEM_RELEASE 0x8000
#define MEM_FREE 0x10000
#define MEM_PRIVATE 0x20000
#define PAGE_NOACCESS 0x01
#define PAGE_READONLY 0x02
#define PAGE_READWRITE 0x04
#define PAGE_EXECUTE_READWRITE 0x40
#define PAGE_GUARD 0x100

typedef struct {
    PVOID BaseAddress, AllocationBase;
    DWORD AllocationProtect;
    SIZE_T RegionSize;
    DWORD State, Protect, Type;
} MEMORY_BASIC_INFORMATION;

static inline int swr_prot_flag_(DWORD p) {
    return (p == PAGE_NOACCESS) ? 0 : (p == PAGE_READONLY) ? 1 : 2;
}

static inline LPVOID VirtualAlloc(LPVOID a, SIZE_T n, DWORD type, DWORD prot) {
    if (a && !(type & MEM_RESERVE)) {
        if (orbitals_vm_commit(a, (uint64_t)n) != 0) return NULL;
        if (prot != PAGE_READWRITE) orbitals_vm_protect(a, (uint64_t)n, swr_prot_flag_(prot));
        return a;
    }
    if (a) {
        if (!orbitals_vm_reserve_identity((uint64_t)(uintptr_t)a, (uint64_t)n)) return NULL;
        if (type & MEM_COMMIT) {
            if (orbitals_vm_commit(a, (uint64_t)n) != 0) return NULL;
            if (prot != PAGE_READWRITE) orbitals_vm_protect(a, (uint64_t)n, swr_prot_flag_(prot));
        }
        return a;
    }
    void *p = orbitals_vm_reserve_any((uint64_t)n);
    if (!p) return NULL;
    if (type & MEM_COMMIT) {
        if (orbitals_vm_commit(p, (uint64_t)n) != 0) return NULL;
        if (prot != PAGE_READWRITE) orbitals_vm_protect(p, (uint64_t)n, swr_prot_flag_(prot));
    }
    return p;
}

static inline BOOL VirtualFree(LPVOID a, SIZE_T n, DWORD type) {
    if (!a) return FALSE;
    if (type == MEM_RELEASE) {
        uint64_t rbase = 0, rsize = 0;
        if (!n && orbitals_vm_query_state((uint64_t)(uintptr_t)a, &rbase, &rsize) > 0) n = (SIZE_T)rsize;
        return n ? (orbitals_vm_decommit(a, (uint64_t)n) == 0) : TRUE;
    }
    return orbitals_vm_decommit(a, (uint64_t)n) == 0;
}

static inline BOOL VirtualProtect(LPVOID a, SIZE_T n, DWORD prot, DWORD *old) {
    if (old) *old = PAGE_READWRITE;
    return orbitals_vm_protect(a, (uint64_t)n, swr_prot_flag_(prot)) == 0;
}

static inline SIZE_T VirtualQuery(LPCVOID a, MEMORY_BASIC_INFORMATION *mi, SIZE_T sz) {
    (void)sz;
    memset(mi, 0, sizeof *mi);
    uint64_t rbase = 0, rsize = 0;
    int st = orbitals_vm_query_state((uint64_t)(uintptr_t)a, &rbase, &rsize);
    mi->BaseAddress = (PVOID)(uintptr_t)rbase;
    mi->AllocationBase = (PVOID)(uintptr_t)rbase;
    mi->RegionSize = (SIZE_T)rsize;
    mi->Type = MEM_PRIVATE;
    if (st == 3) {
        mi->State = MEM_COMMIT;
        mi->Protect = PAGE_READWRITE;
    } else if (st == 2) {
        mi->State = MEM_COMMIT;
        mi->Protect = PAGE_READONLY;
    } else if (st == 1) {
        mi->State = MEM_RESERVE;
        mi->Protect = PAGE_NOACCESS;
    } else {
        mi->State = MEM_FREE;
        mi->Protect = PAGE_NOACCESS;
    }
    return sizeof *mi;
}

static inline BOOL IsBadReadPtr(const void *p, uintptr_t n) {
    MEMORY_BASIC_INFORMATION mi;
    (void)n;
    return !VirtualQuery(p, &mi, sizeof mi) || mi.State != MEM_COMMIT;
}

static inline void *_aligned_malloc(size_t n, size_t al) {
    void *p = NULL;
    return posix_memalign(&p, al < sizeof(void *) ? sizeof(void *) : al, n) ? NULL : p;
}
static inline void _aligned_free(void *p) { free(p); }

/* ---- Static PS5 Vulkan ICD resolution (zero dlopen) ---- */
#define SWR_PS5_VK_HANDLE ((HMODULE)(uintptr_t)0x564B5035u)
static inline HMODULE GetModuleHandleA(const char *n) {
    if (n && strstr(n, "vulkan")) return SWR_PS5_VK_HANDLE;
    return (HMODULE)(uintptr_t)1u;
}
#define GetModuleHandleW(n) GetModuleHandleA(NULL)
static inline HMODULE LoadLibraryA(const char *n) {
    if (n && strstr(n, "vulkan")) return SWR_PS5_VK_HANDLE;
    return NULL;
}
static inline void *GetProcAddress(HMODULE m, const char *s) {
    if (m == SWR_PS5_VK_HANDLE && s && strcmp(s, "vkGetInstanceProcAddr") == 0) {
        return (void *)(uintptr_t)vk_icdGetInstanceProcAddr;
    }
    return NULL;
}
static inline BOOL FreeLibrary(HMODULE m) { (void)m; return TRUE; }

/* ---- Files (all paths normalize '\\' -> '/') ---- */
typedef struct {
    ULONG_PTR Internal, InternalHigh;
    union {
        struct { DWORD Offset, OffsetHigh; };
        PVOID Pointer;
    };
    HANDLE hEvent;
} OVERLAPPED;

#define GENERIC_READ 0x80000000u
#define GENERIC_WRITE 0x40000000u
#define FILE_SHARE_READ 1
#define FILE_SHARE_WRITE 2
#define FILE_SHARE_DELETE 4
#define CREATE_NEW 1
#define CREATE_ALWAYS 2
#define OPEN_EXISTING 3
#define OPEN_ALWAYS 4
#define TRUNCATE_EXISTING 5
#define FILE_ATTRIBUTE_NORMAL 0x80
#define FILE_FLAG_SEQUENTIAL_SCAN 0x08000000
#define FILE_BEGIN 0
#define FILE_END 2

static inline void swr_norm_a_(const char *in, char *out, size_t cap) {
    size_t i = 0;
    if (in) {
        for (; in[i] && i + 1 < cap; i++) out[i] = (in[i] == '\\') ? '/' : in[i];
    }
    out[i] = 0;
}

static inline void swr_w2a_(const wchar_t *w, char *o, size_t n) {
    size_t i = 0;
    if (w) {
        for (; w[i] && i + 1 < n; i++) o[i] = (w[i] == L'\\') ? '/' : (char)(w[i] & 0xFF);
    }
    o[i] = 0;
}

static inline HANDLE CreateFileA(const char *p0, DWORD acc, DWORD share, void *sec, DWORD disp, DWORD fl, HANDLE t) {
    (void)share; (void)sec; (void)fl; (void)t;
    char p[4096];
    swr_norm_a_(p0, p, sizeof p);
    int o = (acc & GENERIC_WRITE) ? ((acc & GENERIC_READ) ? O_RDWR : O_WRONLY) : O_RDONLY;
    if (disp == CREATE_ALWAYS) o |= O_CREAT | O_TRUNC;
    else if (disp == OPEN_ALWAYS) o |= O_CREAT;
    else if (disp == CREATE_NEW) o |= O_CREAT | O_EXCL;
    else if (disp == TRUNCATE_EXISTING) o |= O_TRUNC;
    int fd = open(p, o | O_CLOEXEC, 0666);
    if (fd < 0) return INVALID_HANDLE_VALUE;
    swr_wh *h = (swr_wh *)calloc(1, sizeof *h);
    if (!h) { close(fd); return INVALID_HANDLE_VALUE; }
    h->kind = 3;
    h->fd = fd;
    return h;
}
static inline HANDLE CreateFileW(const wchar_t *w, DWORD acc, DWORD share, void *sec, DWORD disp, DWORD fl, HANDLE t) {
    char p[4096];
    swr_w2a_(w, p, sizeof p);
    return CreateFileA(p, acc, share, sec, disp, fl, t);
}
static inline int swr_fd_(HANDLE h) { return ((swr_wh *)h)->fd; }
static inline BOOL ReadFile(HANDLE h, void *b, DWORD n, DWORD *got, OVERLAPPED *ov) {
    ssize_t r = ov ? pread(swr_fd_(h), b, n, (off_t)(((uint64_t)ov->OffsetHigh << 32) | ov->Offset))
                   : read(swr_fd_(h), b, n);
    if (r < 0) { if (got) *got = 0; return FALSE; }
    if (got) *got = (DWORD)r;
    return TRUE;
}
static inline BOOL WriteFile(HANDLE h, const void *b, DWORD n, DWORD *put, OVERLAPPED *ov) {
    ssize_t r = ov ? pwrite(swr_fd_(h), b, n, (off_t)(((uint64_t)ov->OffsetHigh << 32) | ov->Offset))
                   : write(swr_fd_(h), b, n);
    if (r < 0) { if (put) *put = 0; return FALSE; }
    if (put) *put = (DWORD)r;
    return TRUE;
}
static inline BOOL FlushFileBuffers(HANDLE h) { return fsync(swr_fd_(h)) == 0; }
static inline BOOL GetFileSizeEx(HANDLE h, LARGE_INTEGER *s) {
    struct stat st;
    if (fstat(swr_fd_(h), &st)) return FALSE;
    s->QuadPart = st.st_size;
    return TRUE;
}
static inline BOOL SetFilePointerEx(HANDLE h, LARGE_INTEGER d, LARGE_INTEGER *np, DWORD how) {
    off_t r = lseek(swr_fd_(h), (off_t)d.QuadPart, how == FILE_END ? SEEK_END : how == 1 ? SEEK_CUR : SEEK_SET);
    if (np) np->QuadPart = r;
    return r >= 0;
}
static inline BOOL SetEndOfFile(HANDLE h) {
    off_t p = lseek(swr_fd_(h), 0, SEEK_CUR);
    return ftruncate(swr_fd_(h), p) == 0;
}
static inline BOOL CreateDirectoryA(const char *p0, void *sec) {
    (void)sec;
    char p[4096];
    swr_norm_a_(p0, p, sizeof p);
    return mkdir(p, 0777) == 0;
}
static inline BOOL DeleteFileA(const char *p0) {
    char p[4096];
    swr_norm_a_(p0, p, sizeof p);
    return unlink(p) == 0;
}
#define MOVEFILE_REPLACE_EXISTING 1
#define MOVEFILE_WRITE_THROUGH 8
static inline BOOL MoveFileExA(const char *a0, const char *b0, DWORD f) {
    (void)f;
    char a[4096], b[4096];
    swr_norm_a_(a0, a, sizeof a);
    swr_norm_a_(b0, b, sizeof b);
    return rename(a, b) == 0;
}
static inline DWORD GetLastError(void) { return (DWORD)errno; }
static inline void SetLastError(DWORD e) { errno = (int)e; }
static inline void OutputDebugStringA(const char *s) { orbitals_ps5_klog(s); }

#define PIPE_ACCESS_DUPLEX 3
#define PIPE_TYPE_BYTE 0
#define PIPE_READMODE_BYTE 0
#define PIPE_WAIT 0
static inline HANDLE CreateNamedPipeA(const char *n, DWORD a, DWORD b, DWORD c, DWORD d, DWORD e, DWORD f, void *g) {
    (void)n;(void)a;(void)b;(void)c;(void)d;(void)e;(void)f;(void)g;
    return INVALID_HANDLE_VALUE;
}
static inline BOOL ConnectNamedPipe(HANDLE h, void *o) { (void)h; (void)o; return FALSE; }
static inline BOOL DisconnectNamedPipe(HANDLE h) { (void)h; return FALSE; }

#define CP_UTF8 65001
static inline int MultiByteToWideChar(UINT cp, DWORD f, const char *s, int n, wchar_t *d, int dn) {
    (void)cp; (void)f;
    int len = n < 0 ? (int)strlen(s) + 1 : n;
    if (!d || !dn) return len;
    int k = 0;
    for (; k < len && k < dn; k++) d[k] = (wchar_t)(unsigned char)s[k];
    return k;
}
static inline int WideCharToMultiByte(UINT cp, DWORD f, const wchar_t *s, int n, char *d, int dn, const char *def, BOOL *used) {
    (void)cp; (void)f; (void)def; (void)used;
    int len = n < 0 ? (int)wcslen(s) + 1 : n;
    if (!d || !dn) return len;
    int k = 0;
    for (; k < len && k < dn; k++) d[k] = (char)(s[k] & 0xFF);
    return k;
}

#define INVALID_FILE_ATTRIBUTES 0xFFFFFFFFu
#define FILE_ATTRIBUTE_DIRECTORY 0x10
static inline DWORD GetFileAttributesA(const char *p0) {
    char p[4096];
    swr_norm_a_(p0, p, sizeof p);
    struct stat st;
    if (stat(p, &st)) return INVALID_FILE_ATTRIBUTES;
    return S_ISDIR(st.st_mode) ? FILE_ATTRIBUTE_DIRECTORY : FILE_ATTRIBUTE_NORMAL;
}
static inline DWORD GetFileAttributesW(const wchar_t *w) { char p[4096]; swr_w2a_(w, p, sizeof p); return GetFileAttributesA(p); }
static inline BOOL CreateDirectoryW(const wchar_t *w, void *sec) { char p[4096]; swr_w2a_(w, p, sizeof p); return CreateDirectoryA(p, sec); }
static inline FILE *_wfopen(const wchar_t *w, const wchar_t *m) {
    char p[4096], mm[16];
    swr_w2a_(w, p, sizeof p);
    swr_w2a_(m, mm, sizeof mm);
    return fopen(p, mm);
}
static inline BOOL DeleteFileW(const wchar_t *w) { char p[4096]; swr_w2a_(w, p, sizeof p); return DeleteFileA(p); }
static inline BOOL MoveFileExW(const wchar_t *a, const wchar_t *b, DWORD f) {
    char p[4096], q[4096];
    swr_w2a_(a, p, sizeof p);
    swr_w2a_(b, q, sizeof q);
    return MoveFileExA(p, q, f);
}
#define LoadLibraryW(w) ((HMODULE)NULL)
typedef struct { DWORD nLength; void *lpSecurityDescriptor; BOOL bInheritHandle; } SECURITY_ATTRIBUTES;

#define MAX_PATH 260
#define ERROR_PIPE_CONNECTED 535
static inline BOOL QueryThreadCycleTime(HANDLE h, ULONG64 *c) {
    (void)h;
    struct timespec t;
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t);
    *c = (ULONG64)t.tv_sec * 1000000000ULL + (ULONG64)t.tv_nsec;
    return TRUE;
}
typedef struct { WORD wYear, wMonth, wDayOfWeek, wDay, wHour, wMinute, wSecond, wMilliseconds; } SYSTEMTIME;
static inline void GetLocalTime(SYSTEMTIME *s) {
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    struct tm m;
    time_t tt = t.tv_sec;
    localtime_r(&tt, &m);
    s->wYear = (WORD)(m.tm_year + 1900);
    s->wMonth = (WORD)(m.tm_mon + 1);
    s->wDayOfWeek = (WORD)m.tm_wday;
    s->wDay = (WORD)m.tm_mday;
    s->wHour = (WORD)m.tm_hour;
    s->wMinute = (WORD)m.tm_min;
    s->wSecond = (WORD)m.tm_sec;
    s->wMilliseconds = (WORD)(t.tv_nsec / 1000000L);
}
#define GetSystemTime GetLocalTime

static inline USHORT RtlCaptureStackBackTrace(ULONG skip, ULONG n, void **bt, ULONG *hash) {
    (void)skip; (void)n; (void)bt; (void)hash;
    return 0;
}
static inline DWORD GetModuleFileNameA(HMODULE m, char *out, DWORD n) {
    (void)m;
    const char *exe = ORBITALS_PS5_DATA_ROOT "/Orbitals";
    size_t len = strlen(exe);
    if (n == 0) return 0;
    if (len >= n) len = n - 1;
    memcpy(out, exe, len);
    out[len] = 0;
    return (DWORD)len;
}
static inline DWORD GetModuleFileNameW(HMODULE m, wchar_t *out, DWORD n) {
    char p[256];
    DWORD k = GetModuleFileNameA(m, p, sizeof p);
    DWORD i = 0;
    for (; i < k && i + 1 < n; i++) out[i] = (wchar_t)(unsigned char)p[i];
    if (n > 0) out[i] = 0;
    return i;
}

#define CREATE_WAITABLE_TIMER_HIGH_RESOLUTION 2
#define TIMER_ALL_ACCESS 0x1F0003
static inline HANDLE CreateWaitableTimerExW(void *sec, const void *name, DWORD f, DWORD acc) {
    (void)sec; (void)name; (void)f; (void)acc;
    swr_wh *h = (swr_wh *)calloc(1, sizeof *h);
    if (h) h->kind = 4;
    return h;
}
static inline BOOL SetWaitableTimer(HANDLE t, const LARGE_INTEGER *due, LONG per, void *fn, void *arg, BOOL resume) {
    (void)per; (void)fn; (void)arg; (void)resume;
    swr_wh *h = (swr_wh *)t;
    struct timespec n;
    clock_gettime(CLOCK_MONOTONIC, &n);
    int64_t now = (int64_t)n.tv_sec * 1000000000LL + n.tv_nsec;
    h->due_ns = (due->QuadPart < 0) ? (now + (-due->QuadPart) * 100LL) : now;
    return TRUE;
}

#define _snwprintf swprintf
#define YieldProcessor() __builtin_ia32_pause()
static inline BOOL SetEnvironmentVariableA(const char *n, const char *v) {
    return (v ? setenv(n, v, 1) : unsetenv(n)) == 0;
}

static inline int localtime_s(struct tm *o, const time_t *t) { return localtime_r(t, o) ? 0 : 1; }
static inline int gmtime_s(struct tm *o, const time_t *t) { return gmtime_r(t, o) ? 0 : 1; }
#define _mkgmtime timegm
#define _lock_file flockfile
#define _unlock_file funlockfile
static inline int _putenv_s(const char *n, const char *v) { return (v && *v) ? setenv(n, v, 1) : unsetenv(n); }
static inline int _putenv(const char *s) {
    if (!s) return -1;
    const char *eq = strchr(s, '=');
    if (!eq) return unsetenv(s);
    char k[256];
    size_t kl = (size_t)(eq - s);
    if (kl >= sizeof k) kl = sizeof k - 1;
    memcpy(k, s, kl);
    k[kl] = 0;
    return setenv(k, eq + 1, 1);
}

#define EXCEPTION_ACCESS_VIOLATION 0xC0000005u
#define EXCEPTION_CONTINUE_EXECUTION (-1)
#define EXCEPTION_CONTINUE_SEARCH 0
#define EXCEPTION_EXECUTE_HANDLER 1
typedef struct { DWORD ExceptionCode; DWORD NumberParameters; ULONG_PTR ExceptionInformation[15]; } EXCEPTION_RECORD;
typedef struct { DWORD64 Rbp, Rip, Rsp; } CONTEXT;
typedef struct { EXCEPTION_RECORD *ExceptionRecord; CONTEXT *ContextRecord; } EXCEPTION_POINTERS;

#ifdef __cplusplus
}
#endif
#endif /* SWR_PS5_WINDOWS_H */
