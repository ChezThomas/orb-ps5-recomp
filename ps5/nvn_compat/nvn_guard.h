/*
 * orbitals-ps5-recomp — PS5 ABI-safe sigsetjmp NVN guarded memory access.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#pragma once
#include <setjmp.h>

#ifdef __cplusplus
extern "C" {
#endif
extern __thread sigjmp_buf *nvn_guard_cur_ps5;
#ifdef __cplusplus
}
#endif

/* SA_NODEFER is installed on SIGSEGV/SIGBUS in orbitals_vm_ps5.c, so savemask=0
 * avoids a sigprocmask kernel syscall on every guarded guest read (~35k/frame). */
#define NVN_GUARDED(fail) \
    sigjmp_buf gb_ps5_; \
    sigjmp_buf *gb_prev_ps5_ = nvn_guard_cur_ps5; \
    if (sigsetjmp(gb_ps5_, 0)) { \
        nvn_guard_cur_ps5 = gb_prev_ps5_; \
        fail; \
    } \
    nvn_guard_cur_ps5 = &gb_ps5_;

#define NVN_GUARD_END() (nvn_guard_cur_ps5 = gb_prev_ps5_)
