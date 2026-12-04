# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import struct
import subprocess

import pytest

from scripts.build_nvn_ps5 import DEFAULT_UPSTREAM, stage_patched_nvn_file
from scripts.pack_nxs_cache import ENTRY_FMT, HEADER_FMT, pack_cache


@pytest.fixture(scope="module")
def pack_reader(tmp_path_factory):
    cc = shutil.which("cc")
    if os.name != "posix" or cc is None:
        pytest.skip("the PS5 pack reader test needs a POSIX host C compiler")
    work = tmp_path_factory.mktemp("reader")
    gfx = DEFAULT_UPSTREAM / "runtime/nvn/gfx"
    staged = stage_patched_nvn_file(gfx / "nxs_rt.c", work).read_text()
    # Compile the actual staged key table and pack reader without the console backend.
    start = staged.index("enum { E_UNKNOWN")
    end = staged.index("static int chain_of(", start)
    (work / "reader.inc").write_text(staged[start:end])
    harness = work / "test.c"
    harness.write_text(r"""
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include "nxs_rt.h"
#define LOG(...) ((void)0)
#define die(...) abort()
static nxs_counts g_n;
static unsigned reads;
static ssize_t counted_pread(int fd, void *buf, size_t size, off_t off) {
    ++reads;
    return pread(fd, buf, size, off);
}
#define pread counted_pread
#include "reader.inc"
int main(int argc, char **argv) {
    nxs_pack_try_open(argv[1]);
    reads = 0;  /* Exclude opening the header and index. */
    for (int i = 2; i < argc; ++i) {
        ent *e = find(argv[i], 1);
        if (!nxs_pack_load(e) || e->sh.json[e->sh.json_size] != 0) return 1;
        fwrite(e->sh.spv, 1, e->sh.spv_size, stdout);
        fwrite(e->sh.json, 1, e->sh.json_size, stdout);
    }
    fprintf(stderr, "%u\n", reads);
    return 0;
}
""")
    binary = work / "reader"
    subprocess.run([cc, "-std=gnu11", "-I", str(gfx), str(harness), "-o", str(binary)], check=True)
    return binary


@pytest.mark.parametrize("gap,reads_per_shader", [(0, 1), (12, 2)])
def test_read_packed_shader_and_reflection(tmp_path, pack_reader, gap, reads_per_shader):
    vk = tmp_path / "vk"
    vk.mkdir()
    (vk / "CHAIN").write_text("0123456789abcdef")
    key = "1234567890abcdef"
    spv = struct.pack("<5I", 0x07230203, 0x00010000, 0, 1, 0)
    reflection = b'{"stage":"vs"}'
    (vk / f"{key}.spv").write_bytes(spv)
    (vk / f"{key}.json").write_bytes(reflection)
    pack = tmp_path / "orbitals_shaders.pack"
    pack_cache(tmp_path, pack)
    if gap:
        blob = bytearray(pack.read_bytes())
        pos = struct.calcsize(HEADER_FMT)
        name, spv_off, spv_len, json_off, json_len = struct.unpack_from(ENTRY_FMT, blob, pos)
        blob[json_off:json_off] = bytes(gap)
        struct.pack_into(ENTRY_FMT, blob, pos, name, spv_off, spv_len, json_off + gap, json_len)
        pack.write_bytes(blob)
    result = subprocess.run([pack_reader, tmp_path, key], capture_output=True, check=True)
    assert result.stdout == spv + reflection
    assert int(result.stderr) == reads_per_shader
