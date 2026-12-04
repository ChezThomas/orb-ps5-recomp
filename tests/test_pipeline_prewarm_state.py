# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.build_nvn_ps5 import DEFAULT_UPSTREAM, stage_patched_nvn_file


def test_prewarm_decodes_the_shipped_pipeline_state(tmp_path):
    cc = shutil.which("cc")
    if not cc:
        pytest.skip("the staged pipeline reader test needs a C compiler")
    src = DEFAULT_UPSTREAM / "runtime/nvn/vk/vk_pipe.c"
    staged = stage_patched_nvn_file(src, tmp_path).read_text()
    reader = staged[staged.index("typedef struct { char sh[5][64]"):staged.index("static const vks_shader *pw_shader")]
    (tmp_path / "reader.inc").write_text(reader)
    seed = Path(__file__).resolve().parents[1] / "ps5/pipeline_seed.tsv"
    lines = seed.read_text().splitlines()
    graphics = [line.split("\t")[-1] for line in lines if line.startswith("G\t")]
    # Use both letter cases accepted by the portable text format.
    copy = tmp_path / "pipelines.tsv"
    copy.write_text("".join(
        "\t".join(parts[:-1] + [parts[-1].upper() if i % 2 else parts[-1]]) + "\n"
        for i, parts in enumerate(line.split("\t") for line in lines)
    ))
    source = tmp_path / "read.c"
    source.write_text(r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <stdarg.h>
typedef void *HANDLE;
typedef struct { char data[256]; } vkp_gkey;
static const char *input_path;
static unsigned scans;
static int counted_scan(const char *text, const char *format, ...) {
    va_list ap; va_start(ap, format); ++scans;
    int result = vsscanf(text, format, ap);
    va_end(ap); return result;
}
#define sscanf counted_scan
#define _wfopen(p, mode) fopen(input_path, "rb")
#define line_hash(l) 0
#define AcquireSRWLockExclusive(lock) ((void)0)
#define ReleaseSRWLockExclusive(lock) ((void)0)
#define vk_hm_get(table, hash) NULL
#define vk_hm_put(table, hash, value) ((void)0)
#define VKLOG(...) ((void)0)
#include "reader.inc"
int main(int argc, char **argv) {
    input_path = argv[1];
    pw_read(L"", "");
    for (int i = 0; i < g_pw.n; ++i) {
        pw_ent *e = &g_pw.e[i];
        if (!e->cs) {
            for (unsigned j = 0; j < e->tn; ++j) printf("%02x", e->tail[j]);
            putchar('\n');
        }
    }
    fprintf(stderr, "%u\n", scans);
    free(g_pw.e);
    return 0;
}
""")
    binary = tmp_path / "reader"
    subprocess.run([cc, "-std=c11", "-O2", source, "-o", binary], check=True)
    for input_file in (seed, copy):
        result = subprocess.run([binary, input_file], check=True, text=True, capture_output=True)
        assert result.stdout.splitlines() == [tail.lower() for tail in graphics]
        assert int(result.stderr) == 0

    # Keep the existing formatted reader's handling of partial noncanonical tails.
    prefix = next(line.rsplit("\t", 1)[0] for line in lines if line.startswith("G\t"))
    copy.write_text(f"{prefix}\tab+300zzff\n{prefix}\taB3\n")
    result = subprocess.run([binary, copy], check=True, text=True, capture_output=True)
    assert result.stdout.splitlines() == ["ab0300", "ab"]


@pytest.mark.parametrize(("old", "new"), [
    ("static void pw_read(", "static void pw_read ("),
    ('"%2x", &v', '"%2X", &v'),
])
def test_alternate_upstream_reader_is_left_intact(tmp_path, old, new):
    original = (DEFAULT_UPSTREAM / "runtime/nvn/vk/vk_pipe.c").read_text()
    assert original.count(old) == 1
    alternate = original.replace(old, new)
    source = tmp_path / "vk_pipe.c"
    source.write_text(alternate)
    staged = stage_patched_nvn_file(source, tmp_path / "staged").read_text()
    reader = "typedef struct { char sh[5][64]"
    assert staged.split(reader, 1)[1] == alternate.split(reader, 1)[1]
