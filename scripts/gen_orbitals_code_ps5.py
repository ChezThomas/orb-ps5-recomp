#!/usr/bin/env python3
# orbitals-ps5-recomp — Generate & cross-compile Orbitals AArch64->C module for PS5.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate C sources with CODE_BASE=0x40000000 (1 GiB, clear of PS5 PIE eboot.bin at 0x400000)
using unmodified upstream OrbitalsPCRecomp, then cross-compile into liborbitals_code_ps5.a.
"""

from __future__ import annotations

import argparse
import array
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPSTREAM = PROJECT_ROOT / "third_party" / "upstream"
SDK_ROOT = PROJECT_ROOT / "third_party" / "ps5-sdk"
PS5_CODE_BASE = 0x40000000  # 1 GiB: keeps [0x400000, 1 GiB) free for PIE eboot.bin
PS5_ENT_TABLE_RUNTIME_PATH = "/data/orbitals-ps5/Orbitals_data/ent_table.bin"
ENT_TABLE_MAGIC = 0x544E454F  # 'OENT'


def load_kit(sdk_root: Path) -> tuple[Path, Path, dict]:
    kit = sdk_root / "kit"
    tools = sdk_root / "tools" / "bin"
    info = json.loads((kit / "kit.json").read_text(encoding="utf-8"))
    return kit, tools, info


def _read_main_build_id(game_data: Path) -> str:
    main_nso = game_data / "exefs" / "main"
    if not main_nso.is_file():
        return ""
    with main_nso.open("rb") as f:
        hdr = f.read(0x50)
    return hdr[0x40:0x50].hex() if len(hdr) >= 0x50 else ""


def _sha256_file(path: Path | None) -> str:
    if not path or not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_c(upstream: Path, game_data: Path, gen_dir: Path, hints_file: Path | None = None) -> Path:
    build_dir = gen_dir / "Orbitals_build"
    marker = build_dir / ".ps5_code_base.json"
    want_bid = _read_main_build_id(game_data)
    want_hints_sha = _sha256_file(hints_file)
    if marker.is_file():
        try:
            meta = json.loads(marker.read_text(encoding="utf-8"))
            if (
                meta.get("code_base") == PS5_CODE_BASE
                and meta.get("main_build_id") == want_bid
                and meta.get("hints_sha256", "") == want_hints_sha
                and bool(want_bid)
                and (build_dir / "module.c").is_file()
            ):
                print(f"[gen] Reusing generated C in {build_dir} (CODE_BASE=0x{PS5_CODE_BASE:X}, build_id={want_bid})")
                return build_dir
        except Exception:
            pass

    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    gen_dir.mkdir(parents=True, exist_ok=True)
    if hints_file and hints_file.is_file():
        shutil.copy2(hints_file, gen_dir / "Orbitals.hints")
        nhints = sum(1 for ln in hints_file.read_text(encoding="utf-8").splitlines() if ln.strip())
        print(f"[gen] Staged {nhints} execution hints from {hints_file} -> {gen_dir / 'Orbitals.hints'}")

    # Import upstream switchrecomp cleanly in-process without modifying upstream files
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(upstream))
    import nxloader  # type: ignore
    import switchrecomp  # type: ignore

    nxloader.CODE_BASE = PS5_CODE_BASE
    print(f"[gen] Generating Orbitals C code with CODE_BASE=0x{PS5_CODE_BASE:X} -> {gen_dir}")
    old_argv = sys.argv
    try:
        sys.argv = [
            str(upstream / "switchrecomp.py"),
            str(game_data),
            "-o",
            "Orbitals",
            "--outdir",
            str(gen_dir),
            "--target",
            "linux",
            "--backend",
            "headless",
            "--no-build",
            "--no-copy-data",
        ]
        switchrecomp.main()
    finally:
        sys.argv = old_argv

    marker.write_text(
        json.dumps(
            {
                "code_base": PS5_CODE_BASE,
                "main_build_id": want_bid,
                "hints_sha256": want_hints_sha,
                "game_data": str(game_data),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return build_dir


def stage_ps5_cpu_h(upstream: Path, gen_dir: Path) -> Path:
    """Stage a PS5 identity-memory cpu.h (M=0, no 333k wrapper trampolines, no always_inline bloat)."""
    inc_dir = gen_dir / "ps5_inc"
    inc_dir.mkdir(parents=True, exist_ok=True)
    cpu_h = (upstream / "runtime" / "cpu.h").read_text(encoding="utf-8")
    orig_fn = (
        "#define SWR_FN(n) static void n##_b(CPU* __restrict__ c, u8* __restrict__ M, u64 e); \\\n"
        "  void n(CPU* __restrict__ c, u64 e){ n##_b(c,c->mem,e); } \\\n"
        "  static void n##_b(CPU* __restrict__ c, u8* __restrict__ M, u64 e){"
    )
    assert orig_fn in cpu_h, "Unexpected SWR_FN macro in upstream cpu.h"
    cpu_h = cpu_h.replace(
        orig_fn,
        "#define SWR_FN(n) void n(CPU* __restrict__ c, u64 e){ u8* const M = (u8*)0;",
        1,
    )
    assert "#define MP(a)    (M + (u64)(a))" in cpu_h, "Unexpected MP macro in upstream cpu.h"
    cpu_h = cpu_h.replace(
        "#define MP(a)    (M + (u64)(a))",
        "#define MP(a)    ((u8*)(uintptr_t)(u64)(a))",
        1,
    )
    assert "#define SWR_INLINE static inline __attribute__((always_inline))" in cpu_h
    cpu_h = cpu_h.replace(
        "#define SWR_INLINE static inline __attribute__((always_inline))",
        "#define SWR_INLINE static inline",
        1,
    )
    dst = inc_dir / "cpu.h"
    if not dst.is_file() or dst.read_text(encoding="utf-8") != cpu_h:
        dst.write_text(cpu_h, encoding="utf-8", newline="\n")
    return inc_dir


def stage_ps5_hot_cpu_h(upstream: Path, gen_dir: Path) -> Path:
    """Stage hot-chunk PS5 identity-memory cpu.h (M=0, keeps always_inline for top profiled chunks)."""
    inc_dir = gen_dir / "ps5_inc_hot"
    inc_dir.mkdir(parents=True, exist_ok=True)
    cpu_h = (upstream / "runtime" / "cpu.h").read_text(encoding="utf-8")
    orig_fn = (
        "#define SWR_FN(n) static void n##_b(CPU* __restrict__ c, u8* __restrict__ M, u64 e); \\\n"
        "  void n(CPU* __restrict__ c, u64 e){ n##_b(c,c->mem,e); } \\\n"
        "  static void n##_b(CPU* __restrict__ c, u8* __restrict__ M, u64 e){"
    )
    assert orig_fn in cpu_h, "Unexpected SWR_FN macro in upstream cpu.h"
    cpu_h = cpu_h.replace(
        orig_fn,
        "#define SWR_FN(n) void n(CPU* __restrict__ c, u64 e){ u8* const M = (u8*)0;",
        1,
    )
    cpu_h = cpu_h.replace(
        "#define MP(a)    (M + (u64)(a))",
        "#define MP(a)    ((u8*)(uintptr_t)(u64)(a))",
        1,
    )
    dst = inc_dir / "cpu.h"
    if not dst.is_file() or dst.read_text(encoding="utf-8") != cpu_h:
        dst.write_text(cpu_h, encoding="utf-8", newline="\n")
    return inc_dir


def load_chunk_tiers(path: Path | None) -> dict[str, str]:
    """Parse hot_chunks.txt into {chunk_filename: 'O2' | 'O3'}. Optional 2nd token 'O3' selects superhot tier."""
    if not path or not path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.split("#", 1)[0].strip()
        if not s:
            continue
        parts = s.split()
        cname = parts[0] if parts[0].endswith(".c") else f"{parts[0]}.c"
        tier = "O3" if (len(parts) >= 2 and parts[1].upper() == "O3") else "O2"
        out[cname] = tier
    return out


def load_hot_chunks(path: Path | None) -> set[str]:
    return set(load_chunk_tiers(path).keys())


def stage_ps5_module_c(build_dir: Path, game_data: Path) -> tuple[Path, Path]:
    """Offload ENT_OFF/ENT_FN (28.6 MiB .rodata) to ent_table.bin and ENT_ADDR/ENT_PTR (57.1 MiB .bss) to DMEM calloc."""
    mod_src = build_dir / "module.c"
    mod_out = build_dir / "module_ps5.c"
    ent_bin = game_data / "ent_table.bin"

    if (
        mod_out.is_file()
        and ent_bin.is_file()
        and mod_out.stat().st_mtime >= mod_src.stat().st_mtime
        and ent_bin.stat().st_mtime >= mod_src.stat().st_mtime
    ):
        print(f"[mod] Reusing {mod_out.name} + {ent_bin} ({ent_bin.stat().st_size / (1024*1024):.1f} MiB)")
        return mod_out, ent_bin

    t0 = time.time()
    print(f"[mod] Offloading ENT_OFF/ENT_FN/ENT_ADDR/ENT_PTR from {mod_src.name} -> {ent_bin} ...")
    ent_off_vals: array.array | None = None
    ent_fn_vals: array.array | None = None
    ent_count = 0
    out_lines: list[str] = [
        "#include <stdio.h>\n",
        "#include <stdlib.h>\n",
        "extern void orbitals_ps5_klog(const char *msg);\n",
    ]
    re_off = re.compile(r"^static const u32 ENT_OFF\[(\d+)\]=\{(.*)\};$")
    re_fn = re.compile(r"^static const u32 ENT_FN\[(\d+)\]=\{(.*)\};$")
    re_bss = re.compile(r"^static u64 ENT_ADDR\[(\d+)\]; static GuestFn ENT_PTR\[(\d+)\];$")
    re_loop = re.compile(
        r"^\s*for\(u32 i=0;i<(\d+);i\+\+\)\{\s*ENT_ADDR\[i\]=(0x[0-9A-Fa-f]+ULL)\+ENT_OFF\[i\];\s*ENT_PTR\[i\]=FNS\[ENT_FN\[i\]\];\s*\}$"
    )

    with mod_src.open("r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s.startswith("static const u32 ENT_OFF["):
                m = re_off.match(s)
                assert m, "Failed to parse ENT_OFF line"
                ent_count = int(m.group(1))
                ent_off_vals = array.array("I", (int(x) for x in m.group(2).split(",")))
                assert len(ent_off_vals) == ent_count
                out_lines.append("/* ENT_OFF offloaded to external ent_table.bin (PS5 DMEM) */\n")
            elif s.startswith("static const u32 ENT_FN["):
                m = re_fn.match(s)
                assert m, "Failed to parse ENT_FN line"
                fn_count = int(m.group(1))
                assert fn_count == ent_count
                ent_fn_vals = array.array("I", (int(x) for x in m.group(2).split(",")))
                assert len(ent_fn_vals) == fn_count
                out_lines.append("/* ENT_FN offloaded to external ent_table.bin (PS5 DMEM) */\n")
            elif s.startswith("static u64 ENT_ADDR["):
                m = re_bss.match(s)
                assert m, "Failed to parse ENT_ADDR/ENT_PTR line"
                out_lines.append("static u64 *ENT_ADDR = NULL; static GuestFn *ENT_PTR = NULL;\n")
            elif "ENT_ADDR[i]=" in s and "ENT_OFF[i]" in s:
                m = re_loop.match(s)
                assert m, f"Failed to parse ENT init loop: {s}"
                cnt = int(m.group(1))
                cbase = m.group(2)
                out_lines.append(
                    f' if(!ENT_ADDR){{\n'
                    f'   ENT_ADDR=(u64*)calloc({cnt}u, sizeof(u64));\n'
                    f'   ENT_PTR=(GuestFn*)calloc({cnt}u, sizeof(GuestFn));\n'
                    f'   u32 *tmp_off=(u32*)malloc({cnt}u * sizeof(u32));\n'
                    f'   u32 *tmp_fn=(u32*)malloc({cnt}u * sizeof(u32));\n'
                    f'   FILE *ef=fopen("/app0/Orbitals_data/ent_table.bin", "rb");\n'
                    f'   if(!ef) ef=fopen("{PS5_ENT_TABLE_RUNTIME_PATH}", "rb");\n'
                    f'   u32 hdr[2]={{0,0}};\n'
                    f'   if(!ENT_ADDR || !ENT_PTR || !tmp_off || !tmp_fn || !ef ||\n'
                    f'      fread(hdr, 4, 2, ef)!=2 || hdr[0]!=0x{ENT_TABLE_MAGIC:08X}u || hdr[1]!={cnt}u ||\n'
                    f'      fread(tmp_off, 4, {cnt}u, ef)!={cnt}u || fread(tmp_fn, 4, {cnt}u, ef)!={cnt}u){{\n'
                    f'     orbitals_ps5_klog("[orbitals-ps5] FATAL: failed to load {PS5_ENT_TABLE_RUNTIME_PATH}\\n");\n'
                    f'     if(ef) fclose(ef); free(tmp_off); free(tmp_fn); return NULL;\n'
                    f'   }}\n'
                    f'   fclose(ef);\n'
                    f'   for(u32 i=0;i<{cnt}u;i++){{ ENT_ADDR[i]={cbase}+tmp_off[i]; ENT_PTR[i]=FNS[tmp_fn[i]]; }}\n'
                    f'   free(tmp_off); free(tmp_fn);\n'
                    f'   orbitals_ps5_klog("[orbitals-ps5] loaded ent_table.bin ({cnt} entries) into DMEM\\n");\n'
                    f' }}\n'
                )
            else:
                out_lines.append(line)

    assert ent_off_vals is not None and ent_fn_vals is not None and ent_count > 0
    ent_bin.parent.mkdir(parents=True, exist_ok=True)
    tmp_bin = ent_bin.with_suffix(".bin.tmp")
    with tmp_bin.open("wb") as bf:
        bf.write(struct.pack("<II", ENT_TABLE_MAGIC, ent_count))
        bf.write(ent_off_vals.tobytes())
        bf.write(ent_fn_vals.tobytes())
    tmp_bin.replace(ent_bin)
    mod_out.write_text("".join(out_lines), encoding="utf-8", newline="\n")
    print(
        f"[mod] Wrote {ent_bin} ({ent_bin.stat().st_size / (1024*1024):.1f} MiB) & {mod_out.name} "
        f"({mod_out.stat().st_size / (1024*1024):.1f} MiB) in {time.time() - t0:.1f}s (-85.7 MiB from eboot.bin)"
    )
    return mod_out, ent_bin


def compile_code_archive(
    upstream: Path,
    build_dir: Path,
    gen_dir: Path,
    game_data: Path,
    obj_dir: Path,
    sdk_root: Path,
    opt: str,
    jobs: int,
    hot_chunks_file: Path | None = None,
) -> Path:
    kit, tools, info = load_kit(sdk_root)
    place = lambda s: s.replace("{kit}", str(kit))
    clang = str(tools / "clang")
    ar = str(tools / "llvm-ar") if (tools / "llvm-ar").is_file() else (shutil.which("llvm-ar") or "ar")

    ps5_inc = stage_ps5_cpu_h(upstream, gen_dir)
    ps5_inc_hot = stage_ps5_hot_cpu_h(upstream, gen_dir)
    hot_set = load_hot_chunks(hot_chunks_file)
    mod_ps5, _ = stage_ps5_module_c(build_dir, game_data)

    obj_dir.mkdir(parents=True, exist_ok=True)
    target_flags = [place(f) for f in info["target_flags"]]
    base_flags = target_flags + [
        "-march=znver2",
        "-mfma",
        "-mcx16",
        "-ffp-contract=off",
        "-fno-strict-aliasing",
        "-fwrapv",
        "-foptimize-sibling-calls",
        "-fno-asynchronous-unwind-tables",
        "-fno-unwind-tables",
        "-fvisibility=hidden",
        "-ffunction-sections",
        "-fdata-sections",
        "-g0",
        "-Wno-everything",
        f"-O{opt}",
        "-mllvm",
        "-rotation-max-header-size=0",
        "-mllvm",
        "-capture-tracking-max-uses-to-explore=5000",
        f"-I{ps5_inc}",
        f"-I{upstream / 'runtime'}",
    ]
    hot_flags = [
        "-O2" if f == f"-O{opt}" else (f"-I{ps5_inc_hot}" if f == f"-I{ps5_inc}" else f)
        for f in base_flags
    ]
    hot_flags.insert(hot_flags.index("-march=znver2") + 1, "-mavx2")
    # Superhot tier (-O3 -mavx2 with loop rotation enabled) for top-8 UE5 + Wwise DSP chunks
    superhot_flags: list[str] = []
    skip_next = False
    for idx_f, f in enumerate(hot_flags):
        if skip_next:
            skip_next = False
            continue
        if f == "-mllvm" and idx_f + 1 < len(hot_flags) and hot_flags[idx_f + 1] == "-rotation-max-header-size=0":
            skip_next = True
            continue
        superhot_flags.append("-O3" if f == "-O2" else f)

    hot_tiers = load_chunk_tiers(hot_chunks_file) if hot_chunks_file else {}

    # Invalidate cached .o files whenever flags, staged cpu.h, or main build_id change
    sig = hashlib.sha256(
        (" ".join(base_flags) + _read_main_build_id(game_data) + (ps5_inc / "cpu.h").read_text(encoding="utf-8")).encode("utf-8")
    ).hexdigest()
    sig_file = obj_dir / ".flags_sig"
    if not sig_file.is_file() or sig_file.read_text(encoding="utf-8").strip() != sig:
        print(f"[cc] Build flags/cpu.h changed -> clearing stale objects in {obj_dir}")
        for old_o in obj_dir.glob("*.o"):
            old_o.unlink(missing_ok=True)
        sig_file.write_text(sig + "\n", encoding="utf-8")

    # Selectively invalidate only chunks whose hot/superhot/cold tier changed
    hot_state_file = obj_dir / ".hot_chunks.json"
    prev_tiers: dict[str, str] = {}
    if hot_state_file.is_file():
        try:
            loaded = json.loads(hot_state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                prev_tiers = {c: "O2" for c in loaded}
            elif isinstance(loaded, dict):
                prev_tiers = dict(loaded)
        except Exception:
            prev_tiers = {}
    all_keys = set(prev_tiers.keys()) | set(hot_tiers.keys())
    changed_hot = {k for k in all_keys if prev_tiers.get(k) != hot_tiers.get(k)}
    if changed_hot:
        print(f"[cc] Selective -O2/-O3 hot-chunk tier changed for {len(changed_hot)} files -> recompiling only those")
        for cname in sorted(changed_hot):
            (obj_dir / (Path(cname).stem + ".o")).unlink(missing_ok=True)
        hot_state_file.write_text(json.dumps(dict(sorted(hot_tiers.items())), indent=2) + "\n", encoding="utf-8")

    srcs = sorted(build_dir.glob("code_*.c"))
    srcs.append(mod_ps5)
    mod_id = build_dir / "module_identity.c"
    if mod_id.is_file():
        srcs.append(mod_id)

    t0 = time.time()
    total = len(srcs)
    done = 0
    failed: list[str] = []

    def _compile_one(src: Path) -> tuple[Path, str | None]:
        obj = obj_dir / (src.stem + ".o")
        if obj.is_file() and obj.stat().st_mtime >= src.stat().st_mtime and obj.stat().st_size > 0:
            return obj, None
        tier = hot_tiers.get(src.name)
        flags = superhot_flags if tier == "O3" else (hot_flags if tier == "O2" else base_flags)
        cmd = [clang, *flags, "-c", str(src), "-o", str(obj)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            return obj, f"{src.name}:\n{(res.stdout + res.stderr)[-2000:]}"
        return obj, None

    objs: list[Path] = []
    print(f"[cc] Cross-compiling {total} generated C files for PS5 (-O{opt}, identity cpu.h, no unwind, jobs={jobs})...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = [ex.submit(_compile_one, s) for s in srcs]
        for fut in concurrent.futures.as_completed(futs):
            obj, err = fut.result()
            done += 1
            if err:
                failed.append(err)
            else:
                objs.append(obj)
            if done % 50 == 0 or done == total:
                elapsed = time.time() - t0
                rate = done / max(elapsed, 0.1)
                eta = (total - done) / max(rate, 0.01)
                print(f"  [cc] {done}/{total} ({elapsed:.0f}s elapsed, ~{eta:.0f}s left)", flush=True)

    if failed:
        print("\n".join(failed[:5]), file=sys.stderr)
        raise SystemExit(f"{len(failed)} generated files failed to compile")

    objs.sort()
    lib = obj_dir / "liborbitals_code_ps5.a"
    rsp = obj_dir / "code_objs.rsp"
    rsp.write_text("\n".join(f'"{o.as_posix()}"' for o in objs) + "\n", encoding="utf-8")
    tmp = obj_dir / "liborbitals_code_ps5.a.tmp"
    tmp.unlink(missing_ok=True)
    print(f"[ar] Archiving {len(objs)} objects -> {lib} ...")
    subprocess.run([ar, "rcsT", str(tmp), f"@{rsp}"], check=True)
    tmp.replace(lib)
    total_obj_mb = sum(o.stat().st_size for o in objs) / (1024 * 1024)
    print(f"[ok] {lib} ready ({len(objs)} objs, {total_obj_mb:.1f} MiB total .o, {time.time() - t0:.1f}s)")
    return lib


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate & cross-compile Orbitals C module for PS5.")
    ap.add_argument("--upstream", type=Path, default=DEFAULT_UPSTREAM)
    ap.add_argument("--game-data", type=Path, default=PROJECT_ROOT / "build" / "game_data")
    ap.add_argument("--gen-dir", type=Path, default=PROJECT_ROOT / "build" / "game_gen_ps5")
    ap.add_argument("--obj-dir", type=Path, default=PROJECT_ROOT / "build" / "game_obj_ps5")
    ap.add_argument("--sdk", type=Path, default=SDK_ROOT)
    ap.add_argument("-O", dest="opt", default="s", choices=("0", "1", "2", "s", "z"))
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--hot-chunks", type=Path, default=PROJECT_ROOT / "ps5" / "hot_chunks.txt")
    ap.add_argument("--hints", type=Path, default=PROJECT_ROOT / "ps5" / "Orbitals.hints")
    args = ap.parse_args(argv)

    build_dir = generate_c(args.upstream.resolve(), args.game_data.resolve(), args.gen_dir.resolve(), hints_file=args.hints)
    compile_code_archive(
        args.upstream.resolve(),
        build_dir,
        args.gen_dir.resolve(),
        args.game_data.resolve(),
        args.obj_dir.resolve(),
        args.sdk.resolve(),
        args.opt,
        args.jobs,
        hot_chunks_file=args.hot_chunks,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
