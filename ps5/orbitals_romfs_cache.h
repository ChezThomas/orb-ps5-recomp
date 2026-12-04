/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef ORBITALS_ROMFS_CACHE_H
#define ORBITALS_ROMFS_CACHE_H

#include <errno.h>

typedef struct {
    const char* path;
    FILE* file;
    u64 last;
    unsigned readers;
} RomFileHandle;

static RomFileHandle rom_handles[NOPEN];
static u64 rom_clock;
static unsigned rom_open, rom_limit = NOPEN, rom_waiters;

/* All cache operations run under g_romlock. The immutable RomFS index owns each path. */
static void rom_close(RomFileHandle* h) {
    fclose(h->file);
    *h = (RomFileHandle){0};
    --rom_open;
}

static void rom_trim(void) {
    /* Leave room for saves and other I/O after reaching a descriptor limit. */
    unsigned limit = rom_open / 2;
    if (limit < rom_limit) rom_limit = limit;
    for (unsigned i = NOPEN; i > 0 && rom_open > rom_limit; --i) {
        RomFileHandle* h = &rom_handles[i - 1];
        if (h->file && !h->readers) rom_close(h);
    }
}

static RomFileHandle* rom_acquire(const char* path) {
    for (;;) {
        RomFileHandle *empty = NULL, *oldest = NULL;
        for (unsigned i = 0; i < NOPEN; ++i) {
            RomFileHandle* h = &rom_handles[i];
            if (h->path == path) {
                ++h->readers;
                h->last = ++rom_clock;
                return h;
            }
            if (!h->file) {
                if (!empty) empty = h;
            } else if (!h->readers && (!oldest || h->last < oldest->last)) {
                oldest = h;
            }
        }

        RomFileHandle* slot = !rom_open || rom_open < rom_limit ? empty : oldest;
        if (!slot) {
            ++rom_waiters;
            pc_wait(&rom_idle, &g_romlock, -1);
            --rom_waiters;
            continue;
        }
        int growing = !slot->file && rom_limit;
        if (slot->file) rom_close(slot);
        slot->file = plat_fopen(path, "rb");
        if (slot->file) {
            slot->path = path;
            slot->last = ++rom_clock;
            slot->readers = 1;
            ++rom_open;
            if (growing) {
                /* A cache hit or replacement needs no probe. On growth, leave a
                   descriptor available even if this open used the last one. */
                FILE* spare = plat_fopen(path, "rb");
                if (spare) fclose(spare);
                else if (errno == EMFILE || errno == ENFILE) rom_trim();
            }
            return slot;
        }
        if (!rom_open || (errno != EMFILE && errno != ENFILE)) return NULL;
        rom_trim();
    }
}

static void rom_release(RomFileHandle* h, int failed) {
    /* New readers must reopen a failed entry. Existing readers still own the file. */
    if (failed) h->path = NULL;
    if (--h->readers == 0) {
        if (!h->path || rom_open > rom_limit) rom_close(h);
        if (rom_waiters) pc_broadcast(&rom_idle);
    }
}

#endif
