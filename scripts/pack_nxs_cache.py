#!/usr/bin/env python3
# orbitals-ps5-recomp — Pack loose nxshader vk/ cache (23k+ files) into one indexed PS5 .pack file.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Converts <cache>/vk/{CHAIN,*.spv,*.json} into a single contiguous, binary-searchable
orbitals_shaders.pack (fast 1-file FTP upload + O(log N) pread() lookup on PS5)."""

from __future__ import annotations

import argparse
import struct
import tempfile
import time
from pathlib import Path

MAGIC = b"NXSPACK1"
HEADER_FMT = "<8sII16s32s"  # 64 bytes
ENTRY_FMT = "<16sQIQI"      # 40 bytes: key[16], spv_off, spv_len, json_off, json_len
assert struct.calcsize(HEADER_FMT) == 64
assert struct.calcsize(ENTRY_FMT) == 40


def pack_cache(cache_dir: Path, out_pack: Path) -> tuple[int, int]:
    vk_dir = cache_dir / "vk"
    chain_path = vk_dir / "CHAIN"
    if not chain_path.is_file():
        raise FileNotFoundError(f"Missing {chain_path}")
    chain_str = chain_path.read_text(encoding="utf-8").strip()
    if len(chain_str) != 16:
        raise ValueError(f"Expected 16-char chain ID in {chain_path}, got {chain_str!r}")
    chain_bytes = chain_str.encode("ascii")

    t0 = time.time()
    keys: list[str] = []
    for spv in vk_dir.iterdir():
        if spv.suffix == ".spv" and len(spv.stem) == 16:
            js = vk_dir / f"{spv.stem}.json"
            if js.is_file():
                keys.append(spv.stem)
    keys.sort()
    count = len(keys)
    if count == 0:
        raise RuntimeError(f"No .spv/.json shader pairs found in {vk_dir}")

    out_pack.parent.mkdir(parents=True, exist_ok=True)
    data_start = 64 + count * 40
    entries: list[tuple[bytes, int, int, int, int]] = []

    with tempfile.TemporaryDirectory(dir=out_pack.parent, prefix=".shader-pack-") as work:
        tmp = Path(work) / "shaders.pack"
        with tmp.open("wb") as fh:
            fh.write(b"\x00" * data_start)
            off = data_start
            for k in keys:
                spv_bytes = (vk_dir / f"{k}.spv").read_bytes()
                json_bytes = (vk_dir / f"{k}.json").read_bytes()
                spv_off = off
                fh.write(spv_bytes)
                off += len(spv_bytes)
                json_off = off
                fh.write(json_bytes)
                off += len(json_bytes)
                entries.append((k.encode("ascii"), spv_off, len(spv_bytes), json_off, len(json_bytes)))

            fh.seek(0)
            fh.write(struct.pack(HEADER_FMT, MAGIC, count, 0, chain_bytes, b"\x00" * 32))
            for e in entries:
                fh.write(struct.pack(ENTRY_FMT, *e))

        tmp.replace(out_pack)
    print(f"[pack] Packed {count} shaders (chain={chain_str}) -> {out_pack} ({off / (1024*1024):.1f} MiB, {time.time() - t0:.1f}s)")
    return count, off


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pack nxshader vk/ cache into single indexed PS5 pack.")
    ap.add_argument("--cache", type=Path, required=True, help="nxshader cache dir containing vk/")
    ap.add_argument("--out", type=Path, required=True, help="Destination orbitals_shaders.pack path")
    args = ap.parse_args(argv)
    pack_cache(args.cache.resolve(), args.out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
