/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef ORBITALS_ROMFS_READ_H
#define ORBITALS_ROMFS_READ_H

#include <errno.h>
#include <limits.h>

static int romfs_read_exact(int fd, u8* dst, u64 size, u64 offset) {
    while (size) {
        size_t chunk = size > INT_MAX ? INT_MAX : (size_t)size;
        ssize_t got = pread(fd, dst, chunk, (off_t)offset);
        if (got < 0 && errno == EINTR) continue;
        if (got < 0) return RC(2,5000); /* Unexpected host I/O error */
        if (!got) return RC(2,4704);    /* HostFileCorrupted: unexpected EOF */
        dst += got;
        offset += (u64)got;
        size -= (u64)got;
    }
    return 0;
}

#endif
