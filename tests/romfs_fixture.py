# SPDX-License-Identifier: GPL-3.0-or-later
"""Build small test images with linked RomFS directories, files and hash chains."""

import struct
from pathlib import PurePosixPath


def make_image(entries, data_first):
    none = 0xffffffff
    dirs = {PurePosixPath('.')}
    files = {PurePosixPath(path): value for path, value in entries.items()}
    for path in files:
        dirs.update(path.parents)
    dirs = sorted(dirs, key=lambda p: p.parts)
    files = dict(sorted(files.items(), key=lambda item: item[0].parts))

    def table_offsets(paths, fixed):
        indices = {}
        size = 0
        for path in paths:
            indices[path] = size
            size += fixed + ((len(path.name.encode()) + 3) & ~3)
        return indices, bytearray(size)

    def sibling(paths, index, path):
        children = [p for p in paths if p != p.parent and p.parent == path.parent]
        if path not in children or children[-1] == path:
            return none
        return index[children[children.index(path) + 1]]

    def first(index, parent):
        return next((off for p, off in index.items() if p != parent and p.parent == parent), none)

    di, dt = table_offsets(dirs, 24)
    fi, ft = table_offsets(files, 32)
    dh = fh = none
    payload = bytearray()
    for path in dirs:
        name, off = path.name.encode(), di[path]
        struct.pack_into('<6I', dt, off, di[path.parent], sibling(dirs, di, path), first(di, path),
                         first(fi, path), dh, len(name))
        dt[off+24:off+24+len(name)] = name
        dh = off
    for path, content in files.items():
        name, off = path.name.encode(), fi[path]
        payload.extend(bytes(-len(payload) % 16))
        struct.pack_into('<IIQQII', ft, off, di[path.parent], sibling(files, fi, path), len(payload),
                         len(content), fh, len(name))
        ft[off+32:off+32+len(name)] = name
        payload += content
        fh = off

    tables = struct.pack('<I', dh) + dt + struct.pack('<I', fh) + ft
    if data_first:
        data = 512
        meta = (data + len(payload) + 3) & ~3
    else:
        meta = 80
        data = (meta + len(tables) + 511) & ~511
    image = bytearray(max(meta + len(tables), data + len(payload)))
    struct.pack_into('<10Q', image, 0, 80, meta, 4, meta+4, len(dt), meta+4+len(dt), 4,
                     meta+8+len(dt), len(ft), data)
    image[meta:meta + len(tables)] = tables
    image[data:data + len(payload)] = payload
    return image
