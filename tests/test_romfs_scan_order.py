# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.build_orbitals_ps5 import DEFAULT_UPSTREAM, stage_runtime_sources


def test_scan_keeps_sorted_entries_with_their_sizes_and_paths(tmp_path):
    cc = shutil.which("cc")
    if sys.platform not in ("darwin", "linux") or cc is None:
        pytest.skip("a macOS or Linux C compiler is required")
    root = Path(__file__).resolve().parents[1]
    staged = stage_runtime_sources(DEFAULT_UPSTREAM, tmp_path / "staged")
    source = tmp_path / "scan.c"
    source.write_text(r"""
#include "svc_fs.c"

enum { width = 4096 };
char g_exedir[1024];
void logf_(int level, const char* text, ...) {}
int plat_dir_open(PDir *d, const char *path) {
    memset(d, 0, sizeof *d);
    if (!strcmp(path, "root")) d->h = (void *)"root";
    else if (!strcmp(path, "root/a")) d->h = (void *)"a";
    else if (!strcmp(path, "root/z")) d->h = (void *)"z";
    else return -1;
    return 0;
}
int plat_dir_next(PDir *d) {
    int pos = d->first++;
    const char *parent = d->h;
    if (strcmp(parent, "root")) {
        if (pos) return 0;
        strcpy(d->name, "shared.asset"); d->is_dir=0; d->size=parent[0]; return 1;
    }
    if (pos >= width + 2) return 0;
    d->is_dir = pos==1 || pos==width;
    if (d->is_dir) strcpy(d->name, pos==1 ? "z" : "a");
    else {
        int i = pos - (pos>1) - (pos>width);
        int id = width-1-i;
        snprintf(d->name, sizeof d->name, "part%06d.asset", id);
        d->size = (1ULL<<34) + id;
    }
    return 1;
}
void plat_dir_close(PDir *d) {}
int main(void) {
    add_dir("", -1);
    scan("root", 0);
    if(ndn!=3 || nfn!=width+2 || dn[0].first_child!=1 || dn[1].next_sib!=2 ||
       dn[2].next_sib!=-1 || dn[0].first_file!=2) return 1;
    for(int i=1;i<=2;i++) {
        const char *name=i==1?"a":"z";
        char path[80]; snprintf(path,sizeof path,"root/%s/shared.asset",name);
        FNode *f=&fn[dn[i].first_file];
        if(strcmp(dn[i].name,name) || dn[i].parent!=0 || f->parent!=i ||
           strcmp(f->name,"shared.asset") || strcmp(f->host,path) || f->size!=(u64)name[0]) return 2;
    }
    for(int i=0;i<width;i++) {
        char file[80],path[100];
        snprintf(file,sizeof file,"part%06d.asset",i);
        snprintf(path,sizeof path,"root/%s",file);
        FNode *f=&fn[i+2];
        if(strcmp(f->name,file) || strcmp(f->host,path) || f->size!=(1ULL<<34)+i ||
           f->parent!=0 || f->next_sib!=(i+1==width?-1:i+3)) return 3;
    }
    return 0;
}
""", encoding="utf-8")
    binary = tmp_path / "scan"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    subprocess.run([
        cc, "-std=gnu11", "-O2", "-fshort-wchar", "-ffunction-sections", "-fdata-sections", strip,
        "-I", str(staged), "-I", str(DEFAULT_UPSTREAM / "runtime"), "-I", str(root / "ps5"),
        str(source), "-o", str(binary),
    ], check=True)
    subprocess.run([str(binary)], check=True, timeout=10)
