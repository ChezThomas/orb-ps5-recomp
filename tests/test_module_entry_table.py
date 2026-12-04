import os
import shutil
import subprocess

import pytest

from scripts.gen_orbitals_code_ps5 import stage_ps5_module_c


def write_module(directory, count):
    offsets = ",".join(str(4 * i) for i in range(count))
    indices = ",".join(str(i % 2) for i in range(count))
    source = directory / "module.c"
    source.write_text(f"""#include <stdint.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef void (*GuestFn)(void);
static void first(void) {{}}
static void second(void) {{}}
static GuestFn FNS[]={{first,second}};
static const u32 ENT_OFF[{count}]={{{offsets}}};
static const u32 ENT_FN[{count}]={{{indices}}};
static u64 ENT_ADDR[{count}]; static GuestFn ENT_PTR[{count}];
static u64 *entries(void){{
 for(u32 i=0;i<{count};i++){{ ENT_ADDR[i]=0x40000000ULL+ENT_OFF[i]; ENT_PTR[i]=FNS[ENT_FN[i]]; }}
 return ENT_ADDR;
}}
""")
    return source


def test_load_entry_table_in_blocks_and_retry_a_short_read(tmp_path):
    cc = shutil.which("cc")
    if not cc:
        pytest.skip("the generated module test requires a C compiler")
    count = 3073
    write_module(tmp_path, count)
    _, table = stage_ps5_module_c(tmp_path, tmp_path)
    data = table.read_bytes()
    (tmp_path / "short_offsets").write_bytes(data[:8 + count * 4 - 4])
    (tmp_path / "short_indices").write_bytes(data[:-4])
    (tmp_path / "stale_index").write_bytes(data[:-4] + (2).to_bytes(4, "little"))
    probe = tmp_path / "probe.c"
    probe.write_text(r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const char *table;
static size_t allocated;
static int calls, fail_at, live;
static void *track_malloc(size_t n) {
    if (++calls == fail_at) return NULL;
    void *p = malloc(n);
    if (p) { allocated += n; ++live; }
    return p;
}
static void *track_calloc(size_t n, size_t s) {
    void *p = track_malloc(n*s);
    return p ? memset(p,0,n*s) : NULL;
}
static void track_free(void *p) { if (p) --live; free(p); }
static FILE *open_table(const char *p, const char *mode) { return fopen(table,mode); }
void orbitals_ps5_klog(const char *msg) {}
#define fopen open_table
#define malloc track_malloc
#define calloc track_calloc
#define free track_free
#include "module_ps5.c"
int main(int argc, char **argv) {
    if (argc > 1) {
        table = argv[1];
        fail_at = argc > 2 ? atoi(argv[2]) : 0;
        if (entries() || ENT_ADDR || ENT_PTR || live) return 1;
    }
    calls = fail_at = 0;
    allocated = 0;
    table = "ent_table.bin";
    if (!entries()) return 2;
    for (unsigned i=0;i<COUNT;i++)
        if (ENT_ADDR[i]!=0x40000000ULL+4*i || ENT_PTR[i]!=FNS[i%2]) return 3;
    if (allocated > COUNT*(sizeof(*ENT_ADDR)+sizeof(*ENT_PTR))) return 4;
    int previous_calls = calls;
    return entries()!=ENT_ADDR || calls!=previous_calls;
}
""")
    binary = tmp_path / "probe"
    subprocess.run([cc, "-std=c11", "-O2", f"-DCOUNT={count}", probe, "-o", binary], check=True)
    subprocess.run([binary], check=True, cwd=tmp_path)
    for failure in (["short_offsets"], ["short_indices"], ["stale_index"], ["missing"],
                    ["ent_table.bin", "1"], ["ent_table.bin", "2"]):
        subprocess.run([binary, *failure], check=True, cwd=tmp_path)


def test_refresh_an_existing_generated_loader(tmp_path):
    source = write_module(tmp_path, 1)
    output = tmp_path / "module_ps5.c"
    output.write_text("stale generated loader")
    table = tmp_path / "ent_table.bin"
    table.touch()
    os.utime(source, (0, 0))
    os.utime(output, (1, 1))
    os.utime(table, (1, 1))
    stage_ps5_module_c(tmp_path, tmp_path)
    assert "stale generated loader" not in output.read_text()
