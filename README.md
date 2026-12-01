# Orbitals PS5-Port (`PPSA99201`)

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Upstream: SwitchRecomp / OrbitalsPCRecomp](https://img.shields.io/badge/Upstream-SwitchRecomp%20%2F%20OrbitalsPCRecomp-purple.svg)](NOTICE.txt)
[![Target: PlayStation 5 (RADV NAVI21)](https://img.shields.io/badge/Target-PS5%20Fat%2FSlim%20(RADV%20NAVI21)-00439C.svg)](docs/ps5_vk_caps.json)
[![Format: ShadowMountPlus .ffpkg (UFS2)](https://img.shields.io/badge/Format-ShadowMountPlus%20.ffpkg%20(UFS2)-36c98e.svg)](builder/ffpkg.py)

> **ES:** Port nativo no oficial de ***Orbitals*** (Nintendo Switch 2) para **PlayStation 5 (Fat / Slim / Pro)** mediante recompilación estática AArch64→C + Vulkan 1.3 (`RADV NAVI21`), construido sobre **[OrbitalsPCRecomp (Liftoff)](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** y **[SwitchRecomp by MZ Labs](NOTICE.txt)**. **100% autocontenido y offline** (solo requiere el PS5 SDK local y tu propia copia legal desencriptada del juego). **Este repositorio NO incluye archivos del juego, claves, shaders compilados ni portadas con derechos de autor.**
>
> **EN:** Unofficial native static recompilation port of ***Orbitals*** (Nintendo Switch 2) for **PlayStation 5 (Fat / Slim / Pro)** using AArch64→C + Vulkan 1.3 (`RADV NAVI21`), built on **[OrbitalsPCRecomp (Liftoff)](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** and **[SwitchRecomp by MZ Labs](NOTICE.txt)**. **100% self-contained and offline** (requires only the local PS5 SDK and your own legally obtained decrypted game copy). **This repository contains ZERO game files, keys, pre-translated shaders, or copyrighted artwork.**

---

## Rendimiento Medido en PS5 / Measured PS5 Performance

- **1080p Nativo · `30.00 FPS` bloqueados (`60.0 FG2X` con Frame Generation óptico 2×)** en 1P, cinemáticas y 2P pantalla dividida (`p50 = 33.33 ms`, GPU `~8.5 ms/frame`).
- **`-Os` Zen 2 I-Cache + `28,175` hints AOT (`ps5/Orbitals.hints`):** elimina stalls de caché de instrucciones y caídas al intérprete en el hilo principal de Unreal Engine 5.
- **`mem_query()` lock-free con seqlock:** elimina el 64.9% de contención en `libkernel` en modo 2P.
- **Zero-Copy UMA + GPU Writeback Diff + `23,134` shaders pre-traducidos offline:** cero compilación de shaders en tiempo real y cero *stutter*.

---

## Características Principales / Key Features

| Subsistema / Subsystem | Implementación PS5 / PS5 Implementation |
|---|---|
| **All-in-One `.ffpkg` (ShadowMountPlus)** | Empaquetado en un único archivo FreeBSD UFS2 (`PPSA99201.ffpkg`) vía **`tools/ufs2tool/UFS2Tool.dll`** (BSD-2-Clause incluido). Montado en solo lectura como `/app0` (`eboot.bin`, `sce_module/`, `sce_sys/`, `exefs/`, `romfs/`, `ent_table.bin`, `orbitals_shaders.pack`, plantilla `Orbitals.ini`), mientras `/data/orbitals-ps5/` mantiene `saves/`, `radv-shader-cache/`, `logs/` y `Orbitals.ini` escribibles. **100% retrocompatible con instalación en carpeta suelta.** |
| **Desktop Builder GUI & AppImage** | App de escritorio **PS5 Orb Builder** en PyQt6 con estética *Retro-Anime Cosmic HUD* y paquete Linux portable **`PS5OrbitalsBuilder-v0.1.0-linux-x64.AppImage`** (~4 MiB). Bilingüe **ES / EN**, modal de conexión FTP a PS5 con **auto-detección de almacenamiento** (Interno `/data`, M.2 NVMe `/mnt/ext1`, USB `/mnt/usb0`), vista previa en vivo del árbol PS5 y despliegue FTP **save-safe**. |
| **100% Autocontenido y Offline** | Incluye en el repo (y dentro del AppImage) el subset mínimo de SwitchRecomp (`third_party/upstream/`), extractor `.nup` (`launcher/nup.py`), traductor offline de shaders (`tools/nxshader/`), decodificador Kraken (`kraken.cpp` verificado por SHA-256) y empaquetador UFS2 (`tools/ufs2tool/`). **Única dependencia externa: `third_party/ps5-sdk`.** |
| **Entrada Desencriptada Únicamente** | Acepta directamente archivos desencriptados **`.nup`**, **`.nsp`** o carpetas extraídas con `exefs/` + `romfs/` (sin `.xci` ni `prod.keys`). |
| **Arte 4K PS5 Auto-Ajustado** | Genera automáticamente `icon0.png` (512×512), `pic0.dds` y `pic1.dds` (3840×2160 `DX10 BC7_UNORM`) y `param.json` (`PPSA99201`) a partir de tu portada local o URL + logo PNG opcional. |
| **Código Recompilado Estático** | Enlace estático sin `dlopen` (`swr_module_static`), `CODE_BASE = 0x40000000` (`1 GiB`), descarga de tabla `ent_table.bin` (`30 MiB`, 3.93M entradas) fuera de `eboot.bin` (`-85.7 MiB`). |
| **Memoria Virtual & Gráficos PS5** | `sceKernelReserveVirtualRange` + DMEM 64 KiB *demand-commit* + páginas nativas de 16 KiB (`ps5/orbitals_vm_ps5.c`). Capa NVN2 → Vulkan 1.3 (`libnvn_ps5.a`) enlazada a `libvulkan_radeon.ps5.a` (`RADV NAVI21`) + `VK_KHR_display` (`1080p` / `1440p` / `4K`). |
| **Mandos, Audio y Saves por Usuario** | DualSense 1P/2P (`libScePad`), giroscopio SixAxis, vibración, iconos nativos PlayStation (`button_layout=playstation`). Audio `libSceAudioOut` 48 kHz estéreo lock-free (`ps5/orbitals_audio_ps5.c`). Partidas guardadas aisladas automáticamente por perfil de PS5 (`sceUserServiceGetInitialUser` → `/data/orbitals-ps5/saves/u_<uid>/`). |

---

## Estructura en PS5 / PS5 Storage Layout

### Modo Recomendado: All-in-One `.ffpkg` (ShadowMountPlus)

```text
<storage>/homebrew/PPSA99201.ffpkg      (Imagen UFS2 montada como /app0 en solo lectura)
  ├── eboot.bin                         (FSELF firmado -Os + 28,175 hints AOT)
  ├── sce_module/libc.prx
  ├── sce_sys/                          (param.json, icon0.png, pic0.dds, pic1.dds)
  ├── Orbitals.ini                      (plantilla inicial 1080p + 60 FG2X)
  ├── Orbitals_data/
  │   ├── ent_table.bin                 (3.93M entry points en DMEM)
  │   ├── exefs/                        (binarios desencriptados del juego)
  │   └── romfs/                        (recursos del juego ~9.6 GiB)
  └── Orbitals_nvn/cache/
      └── orbitals_shaders.pack         (23,134 shaders pre-traducidos)

/data/orbitals-ps5/                     (datos escribibles en la PS5)
  ├── Orbitals.ini                      (copiado desde /app0 en el primer arranque)
  ├── Orbitals_nvn/vk/                  (pipelines Vulkan / RADV)
  ├── radv-shader-cache/                (caché ISA persistente RADV NAVI21)
  ├── saves/                            [PROTEGIDO — nunca se sobrescribe, por usuario PS5]
  └── logs/                             (telemetría y capturas)
```

*(Si desmarcas `.ffpkg` en el Builder, el modo carpeta suelta despliega `<storage>/homebrew/PPSA99201/` + `<storage>/orbitals-ps5/` de forma totalmente retrocompatible.)*

---

## Inicio Rápido con AppImage (Recomendado) / Quick Start with AppImage

### Requisitos en Linux / Linux Host Requirements
- **PS5 Homebrew SDK** (`clang`, `ld.lld`, `llvm-nm`, `ps5-native-tool`, `libvulkan_radeon.ps5.a`, `libps5platform.a`).
- **`python3`**, **`PyQt6`**, **`Pillow`**, **`g++`** (para compilar `libooz_kraken.so`), **`glslang` / `spirv-val` / `spirv-opt`**, y **`.NET 10` (`dotnet`)** (para `nxshader` y `UFS2Tool.dll`).
- Tu propia copia legal desencriptada de *Orbitals* (`.nup`, `.nsp` o carpeta `exefs/` + `romfs/`).

### 1. Clonar, vincular el PS5 SDK y generar el AppImage

```bash
git clone -b feat/ffpkg-shadowmountplus https://gitea.mxlit.com:30008/sojeda/orbitals-ps5-recomp.git
cd orbitals-ps5-recomp

# Vincular tu PS5 SDK local (única dependencia externa)
python3 scripts/setup_ps5_sdk.py --sdk-src /ruta/a/tu/ps5-kit

# Construir el AppImage autocontenido (~4 MiB)
python3 scripts/make_appimage.py

# Abrir la interfaz gráfica PS5 Orb Builder
./out/PS5OrbitalsBuilder-v0.1.0-linux-x64.AppImage
```

> **Tip:** Si ejecutas el AppImage fuera de la carpeta del repositorio, pásale la ruta del SDK con `ORBITALS_PS5_SDK_SRC=/ruta/a/tu/ps5-kit ./PS5OrbitalsBuilder-v0.1.0-linux-x64.AppImage`.

### 2. Flujo dentro de PS5 Orb Builder
1. **Conectar a PS5:** Inicia `ftpsrv` en tu PS5, ingresa IP + puerto (`2121`) y elige el almacenamiento destino (`/data`, `/mnt/ext1` M.2 NVMe o `/mnt/usb0`).
2. **Pestaña `△ 1. Compilar y Shaders`:** Selecciona tu archivo `.nup` / `.nsp` / carpeta, deja marcados **Pre-traducir los 23,134 shaders** y **Empaquetar como `.ffpkg` UFS2 para ShadowMountPlus**.
3. **Pestaña `□ 2. Estructura PS5 y Arte`:** Selecciona tu portada (local o por URL) y logo PNG opcional.
4. **Clic en `⚡ Compilar y Subir a PS5`:** Extrae, recompila (`-Os` + 28,175 hints AOT), firma `eboot.bin`, genera arte 4K BC7, pre-traduce los 23,134 shaders offline, empaqueta `PPSA99201.ffpkg` y lo sube por FTP a `<storage>/homebrew/PPSA99201.ffpkg`.
5. **En tu PS5:** Monta `PPSA99201.ffpkg` con **ShadowMountPlus** y juega.

---

## Uso por Línea de Comandos (CLI) / Command-Line Usage

```bash
# Verificar entorno / Verify environment
./out/PS5OrbitalsBuilder-v0.1.0-linux-x64.AppImage --check --lang es

# Compilar todo desde cero + pre-traducir shaders + empaquetar PPSA99201.ffpkg
python3 -m builder.cli --build \
  --game-dir /ruta/a/tu/Orbitals.nup \
  --build-shaders \
  --pack-ffpkg \
  --cover-image /ruta/a/cover.jpg \
  --logo-image /ruta/a/logo.png \
  --jobs 8

# Subir únicamente el .ffpkg a tu PS5 (save-safe)
python3 -m builder.cli --pack-ffpkg \
  --deploy-ftp 10.0.0.195 --ftp-port 2121 --storage-root /mnt/ext1
```

---

## Pruebas y Verificación / Tests

```bash
QT_QPA_PLATFORM=offscreen python3 -m pytest -q
```

---

## Documentación y Reglas / Documentation

- [docs/GOLDEN_RULE.es.md](docs/GOLDEN_RULE.es.md) · [docs/GOLDEN_RULE.md](docs/GOLDEN_RULE.md) — Regla de Oro, arquitectura PS5 y matriz multi-escenario (ES / EN)
- [docs/ps5_vk_caps.json](docs/ps5_vk_caps.json) — Capacidades Vulkan reales medidas en PS5 Fat/Slim (`RADV NAVI21`)
- [CREDITS.md](CREDITS.md) · [NOTICE.txt](NOTICE.txt) · [LICENSE](LICENSE)

---

## Licencia y Avisos Legales / License & Legal Notices

- La capa nativa PS5, el Builder GUI/AppImage y los scripts propios de este repositorio están licenciados bajo **`GPL-3.0-or-later`** ([LICENSE](LICENSE)).
- El recompilador, el runtime y la capa NVN upstream de **[OrbitalsPCRecomp](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** / **SwitchRecomp by MZ Labs** se utilizan bajo **GNU AGPL v3.0** respetando íntegramente los términos de atribución de [NOTICE.txt](NOTICE.txt) (incluyendo la pantalla de inicio `"SwitchRECOMP (c) 2026 MZ Labs"`).
- **`tools/ufs2tool/`** (`SvenGDK/UFS2Tool`) se distribuye bajo licencia **BSD-2-Clause** ([tools/ufs2tool/LICENSE](tools/ufs2tool/LICENSE)).
- *Orbitals* es propiedad de **Shapefarm Inc.** y **Kepler Interactive Limited**. Este proyecto es un port no oficial y no está afiliado ni respaldado por ellos ni por Nintendo o Sony Interactive Entertainment.
