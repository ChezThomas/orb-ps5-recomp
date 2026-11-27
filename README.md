# Orbitals PS5-Port (`PPSA99201`)

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Upstream: SwitchRecomp / OrbitalsPCRecomp](https://img.shields.io/badge/Upstream-SwitchRecomp%20%2F%20OrbitalsPCRecomp-purple.svg)](NOTICE.txt)
[![Target: PlayStation 5 (RADV NAVI21)](https://img.shields.io/badge/Target-PS5%20Fat%2FSlim%20(RADV%20NAVI21)-00439C.svg)](docs/ps5_vk_caps.json)

> **ES:** Port nativo no oficial de ***Orbitals*** (Nintendo Switch 2) para **PlayStation 5 (Fat / Slim / Pro)** mediante recompilación estática AArch64→C + Vulkan 1.3 (`RADV NAVI21`), construido sobre **[OrbitalsPCRecomp (Liftoff)](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** y **[SwitchRecomp by MZ Labs](NOTICE.txt)**. **Este repositorio NO incluye archivos del juego, claves, shaders compilados ni portadas con derechos de autor.** Debes aportar tu propia copia legal del juego.
>
> **EN:** Unofficial native static recompilation port of ***Orbitals*** (Nintendo Switch 2) for **PlayStation 5 (Fat / Slim / Pro)** using AArch64→C + Vulkan 1.3 (`RADV NAVI21`), built on **[OrbitalsPCRecomp (Liftoff)](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** and **[SwitchRecomp by MZ Labs](NOTICE.txt)**. **This repository contains ZERO game files, keys, pre-translated shaders, or copyrighted artwork.** Bring your own legally obtained copy of the game.

---

## Características Clave / Key Features

| Subsistema / Subsystem | Implementación PS5 / PS5 Implementation |
|---|---|
| **Title ID & Layout** | `PPSA99201` · `/data/homebrew/PPSA99201/` · `/data/orbitals-ps5/` |
| **Código Recompilado / Static Module** | Enlace estático sin `dlopen` vía `swr_module_static` · `CODE_BASE = 0x40000000` (`1 GiB`, libre del PIE `eboot.bin` en `0x400000`) |
| **Memoria Virtual PS5 / PS5 VM** | `sceKernelReserveVirtualRange` + DMEM 64 KiB *demand-commit* con limpieza en VA temporal privada libre de races + páginas nativas de 16 KiB (`ps5/orbitals_vm_ps5.c`) |
| **Gráficos / Graphics** | Capa NVN2 → Vulkan 1.3 (`libnvn_ps5.a`) enlazada estáticamente a `libvulkan_radeon.ps5.a` (`RADV NAVI21`) + `VK_KHR_display` directo HDMI (`1080p` / `1440p` / `4K`) |
| **Shaders Offline (0 Misses)** | Pre-traducción offline desde IoStore (`.utoc`/`.ucas`) + empaquetado indexado `NXSPACK1` (`orbitals_shaders.pack`, búsqueda binaria O(log N) + `pread()`) |
| **Mandos / Controllers** | DualSense 1P/2P (`libScePad`), giroscopio SixAxis, vibración de dos motores, iconos nativos PlayStation (`button_layout=playstation`, `button_accept_bottom=1`) |
| **Audio** | `libSceAudioOut` 48 kHz estéreo S16 con anillo lock-free `240↔256` (`ps5/orbitals_audio_ps5.c`) |
| **Partidas Guardadas / Saves** | Aislamiento automático por usuario PS5 (`sceUserServiceGetInitialUser` → `/data/orbitals-ps5/saves/user_<uid_hex>/`) |
| **Portada 4K PS5 (`shadowmount`)** | Esquema exacto de 4 archivos (`param.json`, `icon0.png` 512×512, `pic0.dds` & `pic1.dds` 3840×2160 `DX10 BC7_UNORM`) generados localmente por el usuario |

---

## Compilación desde Fuente / Building from Source

### Requisitos / Requirements
- Tu propia copia extraída de *Orbitals* (`exefs/` + `romfs/` o contenedor `.nup` extraído localmente en `build/game_data/`).
- Checkout limpio (sin modificar) de `Dimi-Sama/OrbitalsPCRecomp` en `../orbitals-pc-recomp`.
- PS5 Homebrew SDK (`clang`, `ld.lld`, `ps5-native-tool`, `libvulkan_radeon.ps5.a`, `libps5platform.a`) vinculado en `third_party/ps5-sdk/`.
- En host Linux para shaders offline: `python3`, `glslang`, `spirv-val`, `spirv-opt`, `.NET 10` (`dotnet`).

### Pasos / Build Steps

```bash
# 1. Vincular PS5 SDK / Stage PS5 SDK
python3 scripts/setup_ps5_sdk.py --sdk-src /path/to/ps5-kit

# 2. Compilar capa Vulkan NVN2 para PS5 / Build PS5 NVN2 Vulkan layer
python3 scripts/build_nvn_ps5.py --jobs 6

# 3. Generar y compilar código AArch64->C de Orbitals / Generate & cross-compile Orbitals code
python3 scripts/gen_orbitals_code_ps5.py --game-data build/game_data --jobs 6 -O 1

# 4. Compilar runtime PS5, enlazar y firmar eboot.bin / Build runtime, link & sign FSELF
python3 scripts/build_orbitals_ps5.py --jobs 6

# 5. Pre-traducir shaders offline y empaquetar en NXSPACK1 / Pre-translate & pack offline shaders
python3 -B ../orbitals-pc-recomp/tools/nxshader/nxs_kraken.py --out build/kraken
python3 -B ../orbitals-pc-recomp/tools/nxshader/nxs_prepare.py \
  --romfs build/game_data/romfs --cache build/shader_cache --work build/shader_work \
  --decoder build/kraken/libooz_kraken.so --workers 6
python3 scripts/pack_nxs_cache.py --cache build/shader_cache --out build/shader_cache/orbitals_shaders.pack

# 6. Preparar param.json, Orbitals.ini y arte opcional / Prepare PS5 assets
python3 scripts/prepare_ps5_assets.py [--cover /path/to/cover.jpg --logo /path/to/logo.png]

# 7. Desplegar a PS5 (save-safe) y probar / Deploy to PS5 (save-safe) & test
python3 scripts/deploy_orbitals_ftp.py --host <PS5_IP> \
  --game-data build/game_data --shader-pack build/shader_cache/orbitals_shaders.pack
python3 scripts/ps5_test_harness.py --host <PS5_IP> --data-root /data/orbitals-ps5 --launch PPSA99201
```

---

## Documentación y Reglas / Documentation

- [docs/GOLDEN_RULE.es.md](docs/GOLDEN_RULE.es.md) · [docs/GOLDEN_RULE.md](docs/GOLDEN_RULE.md) — Regla de Oro y Matriz Multi-Escenario (ES / EN)
- [docs/ps5_vk_caps.json](docs/ps5_vk_caps.json) — Capacidades Vulkan reales medidas en PS5 Fat/Slim (`RADV NAVI21`)
- [CREDITS.md](CREDITS.md) · [NOTICE.txt](NOTICE.txt) · [LICENSE](LICENSE)

---

## Licencia y Avisos Legales / License & Legal Notices

- La capa nativa PS5 y los scripts propios de este repositorio están licenciados bajo **`GPL-3.0-or-later`** ([LICENSE](LICENSE)).
- El recompilador, el runtime y la capa NVN upstream de **[OrbitalsPCRecomp](https://github.com/Dimi-Sama/OrbitalsPCRecomp)** / **SwitchRecomp by MZ Labs** se utilizan bajo **GNU AGPL v3.0** respetando íntegramente los términos de atribución de [NOTICE.txt](NOTICE.txt) (incluyendo la pantalla de inicio `"SwitchRECOMP (c) 2026 MZ Labs"`).
- *Orbitals* es propiedad de **Shapefarm Inc.** y **Kepler Interactive Limited**. Este proyecto es un port no oficial y no está afiliado ni respaldado por ellos ni por Nintendo o Sony Interactive Entertainment.
