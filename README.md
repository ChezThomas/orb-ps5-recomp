# Orbitals PS5-Port (`PPSA99201`)

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Target: PlayStation 5 (RADV NAVI21)](https://img.shields.io/badge/Target-PS5%20Fat%2FSlim%20(RADV%20NAVI21)-00439C.svg)](docs/ps5_vk_caps.json)
[![Format: ShadowMountPlus .ffpkg (UFS2)](https://img.shields.io/badge/Format-ShadowMountPlus%20.ffpkg%20(UFS2)-36c98e.svg)](builder/ffpkg.py)

> Unofficial native static recompilation port of ***Orbitals*** (Nintendo Switch 2) for **PlayStation 5 (Fat / Slim / Pro)** using AArch64→C static recompilation + Vulkan 1.3 (`RADV NAVI21`), built on **[OrbitalsPCRecomp](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** and **SwitchRecomp**. **100% self-contained and offline** — requires only a local PS5 SDK and your own legally obtained decrypted copy of the game. **This repository contains ZERO game files, keys, pre-translated shaders, or copyrighted artwork.**

---

## Performance on PS5

- **Native 1080p & 1440p · Locked `30.00 FPS` (`60.0 FG2X` with 2× optical-flow Frame Generation)** in 1P, cutscenes, and 2P split-screen — verified over a **16-minute continuous 1440p 2-zone session** (`29.83 FPS` native / `59.7 FG2X` avg, GPU `8.60 ms/frame` avg, audio **`100.0%` real-time avg / `96.6%` min**, `3.6 GiB` DMEM free, `0` crashes).
- **Automatic Local AOT Discovery (`PACIASP`/`BTI`/Gaps) + Address-Range PGO (`-O3 -mavx2` + Inline Hardware FMA3/SIMD):** automatically discovers ~36k uncovered AArch64 functions (`~398k` total, `4.30M` entry points) from your local executable, eliminates ~93.6% of interpreter calls, and auto-vectorizes the top >82% hot UE5 + Wwise DSP ranges (`vaddps`/`vsubps`/`vmulps`/`vfmadd`).
- **Low-Latency PS5 Audio (`~55 ms` chained, `512`-frame prime, `20 ms` cap, prio `600`) + Fair-Share Wwise Workers (`prio 45 → 695`):** keeps lip-sync tight and prevents PS5 preemptive scheduler starvation during heavy 2-zone co-op audio mixing.
- **Lock-free seqlock `mem_query()`:** eliminates `libkernel` mutex contention in 2P split-screen.
- **Zero-Copy UMA + GPU Writeback Diff + `btex_view` (Upstream `#31` Deep Matter Caves laser fix) + `23,134` Pre-Translated Offline Shaders + `1,656`-Pipeline Background Pre-Warming Seed (`ps5/pipeline_seed.tsv`):** pre-warms pipelines in `40.9 ms` from disk cache for near-zero shader/pipeline stutter.

### Why Locked `30 FPS` + 2× Frame Generation (`60 FG2X`) Is Enforced

- *Orbitals* is an Unreal Engine 5 title designed around a 30 FPS simulation rate on Switch 2.
- Unlocking the UE5 simulation to `ue_fps=60` without Frame Generation pushes PS5's Zen 2 CPU past its single-thread budget during heavy gameplay and 2P split-screen, starving Wwise audio and dropping frames.
- Keeping the simulation locked at **`ue_fps=30`** (`TARGET FPS (LOCKED)` in Control Deck) with native Vulkan **2× Optical-Flow Frame Generation (`ps5_framegen=1`)** delivers a smooth **`60.0 FG2X` HDMI output** with clean audio in both **1080p** and **1440p** (and experimental **`4K / 2160p`** at ~42–52 FG2X in heavy scenes).
- Resolution changes auto-save to `/data/orbitals-ps5/Orbitals.ini`; `540P–1080P` apply live, while **`1440P EXP (RESTART)`** / **`4K EXP (RESTART)`** take effect on restart (reflected immediately in both the **MINI** and **COMPACT** HUDs, with `*` while a restart is pending).

---

## Key Features

| Subsystem | PS5 Implementation |
|---|---|
| **All-in-One `.ffpkg` (ShadowMountPlus)** | Packs the entire read-only title into a single FreeBSD UFS2 image (`PPSA99201.ffpkg`) using bundled **`tools/ufs2tool/UFS2Tool.dll`** (BSD-2-Clause, `newfs -b 65536 -f 65536` + mandatory `fsck_ufs -nf` verification). Mounted read-only at `/app0` (`eboot.bin`, `sce_module/`, `sce_sys/`, `exefs/`, `romfs/`, `ent_table.bin`, `orbitals_shaders.pack`, `pipeline_seed.tsv`, and default `Orbitals.ini`), while `/data/orbitals-ps5/` keeps `saves/`, `radv-shader-cache/`, `logs/`, and `Orbitals.ini` writable. **100% backward-compatible with loose-folder installs.** |
| **In-Game `L3 + R3` 3-Mode HUD** | 100% English ASCII overlay cycling `OFF` → **`MINI`** (ultra-compact 1-line pill: `★ 60.0 FG2X \| AUD OK \| 1440P`) → **`COMPACT`** (frametime graph + DMEM/FMEM + live resolution badge) → **`CONTROL DECK`** (`FrameGen 2×` live, `Resolution` `AUTO/540P–1080P` live + `1440P/4K EXP (RESTART)`, `Upscaler` `Standard/Sharp CAS/FSR1 EASU`, `Sharpness`, `Target FPS (LOCKED)` at `30 FPS (60 FG2X)`), auto-saving to `/data/orbitals-ps5/Orbitals.ini`. |
| **Desktop Builder GUI & AppImage** | PyQt6 **PS5 Orb Builder** with a *Retro-Anime Cosmic HUD* theme, live stage progress bar, strict full-UI locking during build/deploy, and portable Linux **`PS5OrbitalsBuilder-v0.2.1-linux-x64.AppImage`** (~4.2 MiB, downloadable from **Releases**). Bilingual **EN / ES** UI, startup PS5 FTP connection modal with **automatic storage detection** (Internal `/data`, M.2 NVMe `/mnt/ext1`, USB `/mnt/usb0`), live PS5 layout preview, and **save-safe** FTP deployment. |
| **100% Self-Contained & Offline** | Bundles the minimal SwitchRecomp subset (`third_party/upstream/`), `.nup` extractor (`launcher/nup.py`), offline shader translator (`tools/nxshader/`), SHA-256 verified Kraken decoder (`kraken.cpp`), UFS2 packager (`tools/ufs2tool/`), and `1,656`-pipeline seed (`ps5/pipeline_seed.tsv`) inside both the repo and the AppImage. **Only external dependency: `third_party/ps5-sdk`.** |
| **Decrypted Input Only** | Accepts decrypted **`.nup`**, **`.nsp`**, or extracted `exefs/` + `romfs/` folders directly (no `.xci` or `prod.keys` required). |
| **Auto-Sized 4K PS5 Artwork** | Automatically generates `icon0.png` (512×512), `pic0.dds` & `pic1.dds` (3840×2160 `DX10 BC7_UNORM`), and `param.json` (`PPSA99201`) from your Cover image (local file or URL) and transparent PNG Logo (both required in the Builder GUI). |
| **Static Recompiled Binary** | Fully static link without `dlopen` (`swr_module_static`), `CODE_BASE = 0x40000000` (`1 GiB`), AOT auto-discovery + address-range PGO (`-O3 -mavx2` inline FMA3/SIMD), and offloaded `ent_table.bin` (`32.8 MiB`, 4.30M entries) keeping `eboot.bin` lean (`-85.7 MiB`). |
| **PS5 Virtual Memory & Graphics** | `sceKernelReserveVirtualRange` + 64 KiB DMEM demand-commit with native 16 KiB pages (`ps5/orbitals_vm_ps5.c`). Static NVN2 → Vulkan 1.3 (`libnvn_ps5.a`) with `btex_view` (Niagara ribbon / Deep Matter Caves `#31` fix) linked against `libvulkan_radeon.ps5.a` (`RADV NAVI21`) + `VK_KHR_display` (`1080p` / `1440p` / `4K`). |
| **Controllers, Audio & Per-User Saves** | DualSense 1P/2P (`libScePad`), SixAxis gyro, dual-motor rumble, native PlayStation button prompts (`button_layout=playstation`). Low-latency lock-free 48 kHz stereo `libSceAudioOut` (`ps5/orbitals_audio_ps5.c`). Automatic per-user PS5 save isolation (`sceUserServiceGetInitialUser` → `/data/orbitals-ps5/saves/u_<uid>/`). |

---

## PS5 Storage Layout

### Recommended: All-in-One `.ffpkg` (ShadowMountPlus)

```text
<storage>/homebrew/PPSA99201.ffpkg      (UFS2 image mounted read-only at /app0)
  ├── eboot.bin                         (Signed FSELF -Os + AOT auto-discovery + address-range PGO)
  ├── sce_module/libc.prx
  ├── sce_sys/                          (param.json, icon0.png, pic0.dds, pic1.dds)
  ├── Orbitals.ini                      (default 1080p + 60 FG2X seed)
  ├── Orbitals_data/
  │   ├── ent_table.bin                 (4.30M entry-point table in DMEM)
  │   ├── exefs/                        (decrypted game binaries)
  │   └── romfs/                        (game assets ~9.6 GiB)
  └── Orbitals_nvn/
      ├── pipeline_seed.tsv             (1,656 pre-warmed Vulkan pipelines)
      └── cache/
          └── orbitals_shaders.pack     (23,134 pre-translated shaders)

/data/orbitals-ps5/                     (writable runtime data on PS5)
  ├── Orbitals.ini                      (seeded from /app0 on first launch)
  ├── Orbitals_nvn/vk/                  (Vulkan / RADV pipeline manifests)
  ├── radv-shader-cache/                (persistent RADV NAVI21 ISA cache)
  ├── saves/                            [PROTECTED — never overwritten, per-user PS5 saves]
  └── logs/                             (telemetry & snapshots)
```

*(Unchecking `.ffpkg` in the Builder deploys the classic loose-folder layout `<storage>/homebrew/PPSA99201/` + `<storage>/orbitals-ps5/` with full backward compatibility.)*

---

> [!TIP]
> ### 💙 Enjoying the port?
>
> If you've gotten some enjoyment out of this project, voluntary tips are always appreciated. Every bit helps support ongoing open-source PS5 homebrew and porting work — thank you!
>
> [![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/Cloudiny)

---

## Quick Start with AppImage (Recommended)

### Linux Host Requirements
- **PS5 Homebrew SDK** (`clang`, `ld.lld`, `llvm-nm`, `ps5-native-tool`, `libvulkan_radeon.ps5.a`, `libps5platform.a`).
- **`python3`**, **`PyQt6`**, **`Pillow`**, **`g++`** (for building `libooz_kraken.so`), **`glslang` / `spirv-val` / `spirv-opt`**, and **`.NET 10` (`dotnet`)** (for `nxshader` and `UFS2Tool.dll`).
- Your own legally obtained decrypted copy of *Orbitals* (`.nup`, `.nsp`, or `exefs/` + `romfs/` folder).

### Disk Space Requirements

| Stage | Approximate Space | Notes |
|---|---:|---|
| Decrypted `.nup` / extracted `exefs` + `romfs` | ~10.0 GB | Extracted game data under `out/_work/game_data/` |
| Recompiled C, objects & offline shader work | ~7.5 GB | `out/_work/` (reusable incremental cache) |
| Final All-in-One `PPSA99201.ffpkg` (PC output) | ~14.4 GB | Single UFS2 image (can be deleted after FTP deploy) |
| **PS5 Console Storage** | **~14.5 GB** | `<storage>/homebrew/PPSA99201.ffpkg` + `/data/orbitals-ps5/` |

### 1. Download from Releases OR Build the AppImage from Source

You can download the pre-built **`PS5OrbitalsBuilder-v0.2.1-linux-x64.AppImage`** directly from **[GitHub Releases](../../releases)** and run it with `ORBITALS_PS5_SDK_SRC=/path/to/ps5-kit ./PS5OrbitalsBuilder-v0.2.1-linux-x64.AppImage`, or build it from source:

```bash
git clone <REPO_URL>
cd orbitals-ps5-recomp

# Stage your local PS5 SDK (only external dependency)
python3 scripts/setup_ps5_sdk.py --sdk-src /path/to/ps5-kit

# Build the self-contained AppImage (~4.2 MiB)
python3 scripts/make_appimage.py

# Launch PS5 Orb Builder GUI
./out/PS5OrbitalsBuilder-v0.2.1-linux-x64.AppImage
```

> **Tip:** When running the AppImage outside the repo folder, point it to your SDK via `ORBITALS_PS5_SDK_SRC=/path/to/ps5-kit ./PS5OrbitalsBuilder-v0.2.1-linux-x64.AppImage`. For verbose PS5 `stderr` debug logs, create an empty `/data/orbitals-ps5/verbose.flag` file on the console (`stderr` is silenced by default to avoid PS5 VFS stalls).

### 2. Inside PS5 Orb Builder
1. **Connect to PS5:** Start `ftpsrv` on your PS5, enter its local IP + port (`2121`), and select your target drive (`/data`, `/mnt/ext1` M.2 NVMe, or `/mnt/usb0`).
2. **Tab `△ 1. Build & Shaders`:** Select your decrypted `.nup` / `.nsp` / game folder and keep **Pre-translate all 23,134 shaders** and **Package as All-in-One UFS2 `.ffpkg` for ShadowMountPlus** checked.
3. **Tab `□ 2. PS5 Layout & Art`:** Pick both your Cover image (local file or URL) and transparent PNG Logo (both required before building).
4. **Click `⚡ Build & Deploy to PS5`:** Extracts the game, recompiles (`-Os` + AOT auto-discovery + address-range PGO), links and signs `eboot.bin`, generates 4K BC7 artwork, pre-translates all 23,134 shaders offline, packs `PPSA99201.ffpkg` (with 1,656 pre-warmed pipelines), and uploads it via FTP to `<storage>/homebrew/PPSA99201.ffpkg`.
5. **On PS5:** Mount `PPSA99201.ffpkg` with **ShadowMountPlus** and launch.

---

## Launch the desktop GUI on macOS

From a source checkout on your Mac, run the following commands to create a
Python environment and generate a Finder launcher.

```bash
python3 -m venv out/macos-venv
out/macos-venv/bin/python -m pip install PyQt6 Pillow
out/macos-venv/bin/python scripts/make_macos_launcher.py
open "out/PS5 Orbitals Builder.app"
```

Keep the app in `out/` and use a Finder alias to launch it from elsewhere.
The GUI and its child scripts use the Python environment you selected during
setup. Use **Verify Kit** to check local dependencies without game files or a
console. Full title builds require a compatible SDK and host tools. The build
pipeline is currently tested on Linux x86-64.

## Command-Line Usage (CLI)

```bash
# Check environment readiness
./out/PS5OrbitalsBuilder-v0.2.1-linux-x64.AppImage --check --lang en

# Full build from scratch + offline shader pre-translation + .ffpkg packaging
python3 -m builder.cli --build \
  --game-dir /path/to/Orbitals.nup \
  --build-shaders \
  --pack-ffpkg \
  --cover-image /path/to/cover.jpg \
  --logo-image /path/to/logo.png \
  --jobs 8

# Deploy only the .ffpkg to PS5 (save-safe)
python3 -m builder.cli --pack-ffpkg \
  --deploy-ftp <PS5_IP> --ftp-port 2121 --storage-root /mnt/ext1
```

---

## Contributing

Contributions and pull requests are very welcome!

- **Windows Builder (Help Wanted):** This port and its Builder AppImage are developed and tested exclusively on **Linux (`x86_64`)**. I do not have a Windows machine or the time to maintain and test a Windows build — **contributors willing to create, package, and test a Windows Builder (GUI / `.exe`) are warmly welcome** to open an issue or pull request.
- **Vulkan Pipeline Seed (`ps5/pipeline_seed.tsv`):** When playing through later chapters on PS5, the runtime appends device-independent pipeline state hashes to `/data/orbitals-ps5/Orbitals_nvn/vk/pipelines.tsv` (pure hashes, zero game data). PRs merging additional chapter entries into `ps5/pipeline_seed.tsv` help eliminate first-run pipeline stutter for everyone.

---

## Tests

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest -q
```

---

## License & Legal Notices

- The native PS5 layer, Builder GUI/AppImage, and build scripts in this repository are licensed under **`GPL-3.0-or-later`** ([LICENSE](LICENSE)).
- Upstream recompiler, runtime, and NVN components from **[OrbitalsPCRecomp](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** / **SwitchRecomp** are licensed under **GNU AGPL v3.0** ([NOTICE.txt](NOTICE.txt), [CREDITS.md](CREDITS.md)).
- **`tools/ufs2tool/`** (`SvenGDK/UFS2Tool`) is licensed under **BSD-2-Clause** ([tools/ufs2tool/LICENSE](tools/ufs2tool/LICENSE)).
- *Orbitals* is owned by **Shapefarm Inc.** and **Kepler Interactive Limited**. This project is an unofficial port and is not affiliated with or endorsed by them, Nintendo, or Sony Interactive Entertainment.
