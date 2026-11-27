#!/usr/bin/env python3
# orbitals-ps5-recomp — Save-safe, resumable FTP uploader for PS5 (PPSA99201).
# SPDX-License-Identifier: GPL-3.0-or-later
"""Uploads eboot.bin, sce_sys/, sce_module/, Orbitals.ini, Orbitals_data/, and orbitals_shaders.pack
to PS5 ftpsrv while strictly preserving /data/orbitals-ps5/saves/."""

from __future__ import annotations

import argparse
import ftplib
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TITLE_ID = "PPSA99201"
DATA_ROOT = "/data/orbitals-ps5"
TITLE_ROOT = f"/data/homebrew/{TITLE_ID}"


def ensure_dirs(ftp: ftplib.FTP, remote_dir: str, created: set[str]) -> None:
    if remote_dir in created:
        return
    parts = [p for p in remote_dir.strip("/").split("/") if p]
    cur = ""
    for p in parts:
        cur += "/" + p
        if cur in created:
            continue
        try:
            ftp.mkd(cur)
        except ftplib.error_perm:
            pass
        created.add(cur)


def remote_size(ftp: ftplib.FTP, remote_path: str) -> int | None:
    try:
        return ftp.size(remote_path)
    except Exception:
        return None


def upload_file(
    ftp: ftplib.FTP,
    local: Path,
    remote: str,
    created: set[str],
    *,
    force: bool = False,
) -> int:
    if "/saves/" in remote or remote.endswith("/saves"):
        raise RuntimeError(f"Refusing to touch protected saves path: {remote}")
    sz = local.stat().st_size
    ensure_dirs(ftp, str(Path(remote).parent).replace("\\", "/"), created)
    if not force:
        rsz = remote_size(ftp, remote)
        if rsz == sz:
            return 0
    t0 = time.time()
    with local.open("rb") as fh:
        ftp.storbinary(f"STOR {remote}", fh, blocksize=262144)
    dt = max(time.time() - t0, 1e-3)
    if sz >= 5 * 1024 * 1024:
        print(f"  [ftp] {remote} ({sz / (1024*1024):.1f} MiB @ {sz / (1024*1024) / dt:.1f} MiB/s)", flush=True)
    return sz


def upload_tree(
    ftp: ftplib.FTP,
    local_root: Path,
    remote_root: str,
    created: set[str],
    *,
    force: bool = False,
) -> tuple[int, int]:
    files = sorted(p for p in local_root.rglob("*") if p.is_file())
    sent_files = 0
    sent_bytes = 0
    for f in files:
        rel = f.relative_to(local_root).as_posix()
        n = upload_file(ftp, f, f"{remote_root}/{rel}", created, force=force)
        if n > 0:
            sent_files += 1
            sent_bytes += n
    return sent_files, sent_bytes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Save-safe resumable FTP deploy for Orbitals PS5-Port.")
    ap.add_argument("--host", default=os.environ.get("PS5_HOST", ""), help="PS5 IP address")
    ap.add_argument("--port", type=int, default=2121)
    ap.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "out" / TITLE_ID)
    ap.add_argument("--game-data", type=Path, default=None, help="Local exefs/+romfs/ dir to upload")
    ap.add_argument("--shader-pack", type=Path, default=None, help="Local orbitals_shaders.pack to upload")
    ap.add_argument("--eboot-only", action="store_true", help="Upload only eboot.bin and Orbitals.ini")
    args = ap.parse_args(argv)
    if not args.host:
        raise SystemExit("Pass --host <PS5_IP> or set PS5_HOST")

    ftp = ftplib.FTP()
    ftp.connect(args.host, args.port, timeout=30)
    ftp.login()
    created: set[str] = set()
    t0 = time.time()
    total_b = 0

    ensure_dirs(ftp, f"{DATA_ROOT}/logs", created)
    ensure_dirs(ftp, f"{DATA_ROOT}/Orbitals_nvn/cache", created)
    ensure_dirs(ftp, f"{DATA_ROOT}/Orbitals_nvn/vk", created)

    eboot = args.out_dir / "eboot.bin"
    if eboot.is_file():
        total_b += upload_file(ftp, eboot, f"{TITLE_ROOT}/eboot.bin", created, force=True)

    ini = args.out_dir / "Orbitals.ini"
    if ini.is_file():
        total_b += upload_file(ftp, ini, f"{DATA_ROOT}/Orbitals.ini", created, force=True)

    if not args.eboot_only:
        if not eboot.is_file():
            print("[ftp] Note: eboot.bin missing locally; skipping sce_sys upload to avoid shadowmount 2/2 retry lock")
        else:
            for sub in ("sce_sys", "sce_module"):
                d = args.out_dir / sub
                if d.is_dir():
                    nf, nb = upload_tree(ftp, d, f"{TITLE_ROOT}/{sub}", created, force=(sub == "sce_sys"))
                    total_b += nb
                    print(f"[ftp] {sub}: {nf} files ({nb / (1024*1024):.1f} MiB)")

        if args.game_data is not None and args.game_data.is_dir():
            for sub in ("exefs", "romfs"):
                d = args.game_data / sub
                if d.is_dir():
                    nf, nb = upload_tree(ftp, d, f"{DATA_ROOT}/Orbitals_data/{sub}", created, force=False)
                    total_b += nb
                    print(f"[ftp] Orbitals_data/{sub}: {nf} uploaded ({nb / (1024*1024):.1f} MiB)")
            ent_tbl = args.game_data / "ent_table.bin"
            if ent_tbl.is_file():
                total_b += upload_file(ftp, ent_tbl, f"{DATA_ROOT}/Orbitals_data/ent_table.bin", created, force=False)

        if args.shader_pack is not None and args.shader_pack.is_file():
            nb = upload_file(
                ftp,
                args.shader_pack,
                f"{DATA_ROOT}/Orbitals_nvn/cache/orbitals_shaders.pack",
                created,
                force=False,
            )
            total_b += nb
            print(f"[ftp] orbitals_shaders.pack: {nb / (1024*1024):.1f} MiB")

    ftp.quit()
    print(f"[ok] FTP deploy complete: {total_b / (1024*1024):.1f} MiB in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
