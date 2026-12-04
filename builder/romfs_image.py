# SPDX-License-Identifier: GPL-3.0-or-later
"""Read file extents from a decrypted RomFS without unpacking the image."""

import os
import struct
from collections.abc import Iterator
from typing import BinaryIO


class RomfsFile:
    """A seekable view into one member, with its own cursor."""

    def __init__(self, stream: BinaryIO, offset: int, size: int):
        self.stream = stream
        self.offset = offset
        self.size = size
        self.pos = 0

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_CUR:
            offset += self.pos
        elif whence == os.SEEK_END:
            offset += self.size
        elif whence != os.SEEK_SET:
            raise ValueError("Invalid RomFS seek mode")
        if offset < 0:
            raise ValueError("Negative RomFS member position")
        self.pos = offset
        return offset

    def read(self, size: int = -1) -> bytes:
        available = max(0, self.size - self.pos)
        size = available if size < 0 else min(available, size)
        if size == 0:
            return b""
        self.stream.seek(self.offset + self.pos)
        data = self.stream.read(size)
        if len(data) != size:
            raise ValueError("Truncated RomFS member")
        self.pos += size
        return data


def iter_romfs_files(stream: BinaryIO) -> Iterator[tuple[str, int, int]]:
    """Yield the relative POSIX name, absolute data offset and length of each file."""
    end = stream.seek(0, os.SEEK_END)
    stream.seek(0)
    header = stream.read(80)
    if len(header) != 80:
        raise ValueError("Truncated RomFS header")
    hdr, dh, dh_size, dirs, dirs_size, fh, fh_size, files, files_size, data = struct.unpack('<10Q', header)
    tables = sorted((start, start + size) for start, size in (
        (dh, dh_size), (dirs, dirs_size), (fh, fh_size), (files, files_size)) if size)
    if (hdr != 80 or data < hdr or data > end or dirs_size < 24
            or any(a < hdr or b > end for a, b in tables)
            or any(b > c for (_, b), (c, _) in zip(tables, tables[1:]))):
        raise ValueError("Invalid RomFS table layout")

    def entry(table, size, offset, fmt):
        fixed = fmt.size
        if offset % 4 or offset + fixed > size:
            raise ValueError("Invalid RomFS entry offset")
        stream.seek(table + offset)
        raw = stream.read(fixed)
        if len(raw) != fixed:
            raise ValueError("Truncated RomFS entry")
        record = fmt.unpack(raw)
        length = record[-1]
        if length > 0x300 or offset + fixed + length > size:
            raise ValueError("Invalid RomFS entry name length")
        raw_name = stream.read(length)
        if len(raw_name) != length:
            raise ValueError("Truncated RomFS entry name")
        name = raw_name.decode('utf-8')
        if name in ('.', '..') or any(c in name for c in ('/', '\\', '\0')):
            raise ValueError("Invalid RomFS entry name")
        return record, name

    none = 0xFFFFFFFF
    dir_record, file_record = struct.Struct('<6I'), struct.Struct('<IIQQII')
    pending = [(0, 0, '')]
    seen_dirs, seen_files = set(), set()
    while pending:
        index, parent_index, prefix = pending.pop()
        if index in seen_dirs:
            raise ValueError("Repeated RomFS directory")
        seen_dirs.add(index)
        (parent, sibling, child, file_index, _, _), name = entry(dirs, dirs_size, index, dir_record)
        if parent != parent_index or (index == 0 and (name or sibling != none)) or (index and not name):
            raise ValueError("Invalid RomFS directory")
        directory = prefix + name + '/' if name else prefix
        if sibling != none:
            pending.append((sibling, parent_index, prefix))
        if child != none:
            pending.append((child, index, directory))
        while file_index != none:
            if file_index in seen_files:
                raise ValueError("Repeated RomFS file")
            seen_files.add(file_index)
            (parent, file_index, offset, length, _, _), name = entry(files, files_size, file_index, file_record)
            start = data + offset
            if (not name or parent != index or start + length > end
                    or (length and any(start < b and start + length > a for a, b in tables))):
                raise ValueError("Invalid RomFS file extent or parent")
            yield directory + name, start, length
