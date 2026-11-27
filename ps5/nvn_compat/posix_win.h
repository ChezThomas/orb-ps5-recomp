/*
 * orbitals-ps5-recomp — PS5 POSIX compat header for upstream runtime/nvn/.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef NXRT_POSIX_WIN_H
#define NXRT_POSIX_WIN_H

#include <windows.h>
#include <errno.h>
#include <pthread.h>
#include <pthread_np.h>
#include <sched.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "plat.h"

#define pthread_setname_np(n) (pthread_set_name_np(pthread_self(), (n)), 0)

static inline uint64_t clock_gettime_nsec_np(int clk) {
    return clk == CLOCK_MONOTONIC ? plat_now_ns() : plat_realtime_ns();
}

static inline size_t nxrt_strlcpy(char *d, const char *s, size_t n) {
    size_t l = strlen(s);
    if (n) {
        size_t c = l < n - 1 ? l : n - 1;
        memcpy(d, s, c);
        d[c] = 0;
    }
    return l;
}
#undef strlcpy
#define strlcpy nxrt_strlcpy

static inline int nxrt_mergesort(void *base, size_t n, size_t sz, int (*cmp)(const void *, const void *)) {
    if (n < 2) return 0;
    unsigned char *a = (unsigned char *)base;
    unsigned char *t = (unsigned char *)malloc(n * sz);
    if (!t) return -1;
    for (size_t w = 1; w < n; w *= 2) {
        for (size_t lo = 0; lo < n; lo += 2 * w) {
            size_t mid = lo + w < n ? lo + w : n;
            size_t hi = lo + 2 * w < n ? lo + 2 * w : n;
            size_t i = lo, j = mid, k = lo;
            while (i < mid && j < hi) {
                if (cmp(a + j * sz, a + i * sz) < 0) memcpy(t + k++ * sz, a + j++ * sz, sz);
                else memcpy(t + k++ * sz, a + i++ * sz, sz);
            }
            while (i < mid) memcpy(t + k++ * sz, a + i++ * sz, sz);
            while (j < hi) memcpy(t + k++ * sz, a + j++ * sz, sz);
        }
        memcpy(a, t, n * sz);
    }
    free(t);
    return 0;
}
#undef mergesort
#define mergesort nxrt_mergesort

#endif /* NXRT_POSIX_WIN_H */
