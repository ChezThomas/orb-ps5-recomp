# Créditos y Atribuciones / Credits & Attributions

> **ES:** **Orbitals PS5-Port (`PPSA99201`)** es un port nativo no oficial para PlayStation 5 construido únicamente con código abierto y sin ningún archivo con derechos de autor del juego.  
> **EN:** **Orbitals PS5-Port (`PPSA99201`)** is an unofficial native PlayStation 5 port built strictly from open-source code with zero copyrighted game assets.

---

## Proyectos Upstream / Upstream Projects

| Proyecto / Project | Autores / Authors | Licencia / License | Contribución / Role |
|---|---|---|---|
| **OrbitalsPCRecomp (Liftoff)** | Dimi-Sama & contributors | AGPL-3.0 + [NOTICE.txt](NOTICE.txt) | Port PC estático de *Orbitals*, integración NVN2 Vulkan, pre-traducción IoStore/Kraken de shaders, soporte de iconos PlayStation y giroscopio. |
| **SwitchRecomp** | **MZ Labs** (`SwitchRECOMP (c) 2026 MZ Labs`) | AGPL-3.0 + [NOTICE.txt](NOTICE.txt) | Front-end AArch64→C (`a64.py`, `codegen.py`, `nxloader.py`), runtime Horizon OS/IPC/HID/Audio/FS y pantalla de inicio legal preservada. |
| **nxnative & pokopia-native** | seedds, xFractals & contributors | MIT | Base de la capa NVN2 → Vulkan 1.3 (`runtime/nvn/`). |
| **Ryujinx / Ryubing Shader Translator** | Ryubing / Ryujinx Team | MIT | Traductor `dmsh_xlate` (Ampere/NVN2 → SPIR-V) usado en pre-traducción offline. |
| **ooz (Kraken Decoder)** | Powzix | GPL-3.0-or-later | Decodificador Kraken de código abierto para extraer shaders IoStore localmente en el PC del usuario. |
| **Eden / yuzu Reference Documentation** | Eden Emulator Project & contributors | GPL-3.0-or-later | Referencia técnica de hardware Switch 2 / NVN2. |
| **PS5 Homebrew SDK & RADV NAVI21** | BlackBearReloaded, Mihawk-99, Mesa RADV & PS5 Homebrew community | GPL-3.0-or-later / MIT | Toolchain `x86_64-sie-ps5`, `libvulkan_radeon.ps5.a`, `libps5platform.a`, `ps5-native-tool` y scripts PIE. |
| **astc-encoder, bc7enc_rdo, stb_dxt** | Arm Ltd., Richard Geldreich, Sean Barrett | Apache-2.0 / MIT / Public Domain | Decodificación/transcodificación ASTC y codificación BC7 4K (`pic0.dds`/`pic1.dds`). |
| **Orbit Play Helper & ftpsrv** | Comunidad PS5 Homebrew | Open Source | Despliegue FTP y lanzamiento autónomo en red local. |

---

## Aviso sobre el Juego Original / Original Game Notice

- ***Orbitals*** fue desarrollado por **Shapefarm Inc.** y publicado por **Kepler Interactive Limited**.
- Este repositorio no contiene, distribuye ni enlaza volcados de juegos (`exefs`, `romfs`, `.nup`, `.xci`, `.nsp`), claves criptográficas ni arte con derechos de autor.
