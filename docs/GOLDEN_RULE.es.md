> 🌐 **Idioma / Language:** **Español** | [English](PS5_AUTONOMOUS_PORTING_GOLDEN_RULE.md)

# Regla de Oro para Ports Autónomos de Switch 1 y Switch 2 a PS5

**Ámbito:** Playbook estándar y reutilizable para todos los ports nativos de recompilación estática de Nintendo Switch 1 / Switch 2 a PlayStation 5 (Fat/Slim/Pro) usando PS5 Homebrew SDK + Vulkan RADV NAVI21.  
**Probado en hardware real:** *Donkey Kong Bananza* (`PPSA99200`, Switch 2 v3.2.0 / `dkb458752`) en PS5 Fat/Slim — 1080p 3D a `54.4–57.9 FPS`, `0` shader misses offline, `6,031 MiB` DMEM libre y `0` crashes tras más de 9,500 cuadros.

---

## 1. Higiene Legal, de Credenciales y de Upstream (No Negociable)

1. **Cero Archivos con Derechos de Autor en Git o AppImages:** Nunca commitear ni empaquetar volcados de juego (`exefs/`, `romfs/`, `.xci`, `.nsp`, `.nup`, `.nx`), claves (`prod.keys`, `title.keys`), cachés de shaders compilados (`*.spv`, `*.pack`), binarios `eboot.bin` con código del juego, ni portadas/logos de terceros.
2. **Repositorio Upstream 100% Limpio:** Nunca modificar el repositorio upstream de PC (`dkb-pc-recomp`). Aplicar branding PS5 o overrides únicamente mediante archivos en staging en tiempo de compilación (ej. `build/<mode>/ps5_ui/`).
3. **Arte Personalizado Opcional por el Usuario:** Los builders/AppImages entregan arte geométrico procedural por defecto y exponen controles opcionales de portada y logo (`icon0.png` 512×512, `pic0.png` 1920×1080, `pic1.png` 1920×1080) que se aplican localmente o directo a `/data/homebrew/<TITLE_ID>/sce_sys/` en la PS5.
4. **Nunca Guardar Secretos en Git:** Mantener tokens de FTP / Orbit Play / APIs estrictamente fuera del repositorio (ej. `~/.orbit-play-token.json`, `chmod 600`) y jamás imprimir credenciales en logs o archivos Markdown.
5. **Despliegue Seguro de Partidas Guardadas:** Nunca tocar ni borrar `/data/<port>/saves/` en la PS5. Nunca modificar el `NP Environment` de la consola.

---

## 2. Invariantes de Hardware y Runtime PS5 (Fat/Slim — RADV NAVI21)

1. **UMA Zero-Copy (`DKB_SHADOW=0`):** La PS5 comparte memoria unificada CPU/GPU con `VK_EXT_external_memory_host` (`UMA_ZERO_COPY_OK`). Fijar `setenv("DKB_SHADOW", "0", 0);` al inicio de la plataforma; de lo contrario, el sombreado/copiado de pools de PC desperdicia ~3 GiB de DMEM y decenas de GiB/s por segundo (bajando el rendimiento de ~57 FPS a ~9 FPS).
2. **Demand-Commit Libre de Races (Zeroing en VA Privada Temporal):** Al respaldar nuevas unidades físicas de 64 KiB en DMEM para el espacio virtual guest, mapear primero el DMEM en una VA temporal privada (`tmp = NULL`), ejecutar `memset(tmp, 0, 64K)`, llamar `sceKernelMunmap(tmp, 64K)` y **solo después** mapearla en la VA compartida `unit_addr` con las protecciones exactas de 16 KiB (`RW`/`RO`/`NONE`). Así se eliminan por completo los crashes por páginas sin limpiar en hilos concurrentes.
3. **Configuración Segura de RADV NAVI21:** `gpl = 0`, `replay_threads = 0`, `async_preempt = 0`, `astc_bc = 1`, `astc_bc1 = 1`, `vk_subgroup_pin = 1`, `memory = import`.
4. **Higiene de Mando DualSense en Reposo:** Filtrar los slots desconectados en `SDL_GetGamepads()` mediante `dkb_pad_slot_connected()` y mantener un keepalive de mando virtual de 15 segundos durante la inyección autónoma de botones/sticks para que el juego responda incluso con el DualSense físico apagado.

---

## 3. Bucle Autónomo de Despliegue, Lanzamiento y Pruebas en PS5

Todo port Switch 1 / Switch 2 → PS5 debe incluir estos 5 hooks ligeros activados únicamente por archivo (cero sobrecarga cuando los archivos disparadores no existen en `/data/<port>/`):

| Mecanismo | Archivo Disparador / Endpoint | Propósito |
|---|---|---|
| **1. Despliegue FTP y Logs** | `ftpsrv` en `<PS5_IP>:2121` | Subir `eboot.bin` firmado, `dkb.ini`, arte `sce_sys/`, `romfs.bin`, `shader-cache.pack`; descargar `logs/*.log` y `snap.png`. |
| **2. Cierre Remoto Limpio** | `/data/<port>/exit.flag` | El hilo watchdog revisa cada 100 ms; borra la bandera (`unlink`) y llama `_exit(0)`. Esperar **5 segundos** a que ShellUI desregistre el título antes de relanzar (evita `409 game_failed`). |
| **3. Lanzamiento Autónomo** | Orbit Play Helper `http://<PS5_IP>:34179` | Autenticado con la trust `key` persistente (`~/.orbit-play-token.json`, `0600`). Seguir siempre el protocolo de 4 pasos para nunca recibir `409 busy`. |
| **4. Inyección de Botones y Sticks** | `/data/<port>/cmd_input.txt` | Consultado cada 150 ms en `pad_poll()`, borrado inmediatamente. Soporta `<BTN> <hold_ms>` (`CROSS`, `CIRCLE`, `SQUARE`, `TRIANGLE`, `UP/DOWN/LEFT/RIGHT`, `OPTIONS`, `CREATE`, `L1..R3`, o máscara hex `0x100008`) y `STICK_L <x> <y> <hold_ms>` / `STICK_R <x> <y> <hold_ms>` (`-32767..32767`). |
| **5. Captura del Swapchain en Vivo** | `/data/<port>/snap.flag` | El watchdog llama `vk_present_capture(1)`, espera hasta 500 ms por `vk_present_captured()`, convierte BGRA→RGBA, guarda `/data/<port>/logs/snap.png` con `rt_write_png()` y desactiva la captura. Descargar por FTP e inspeccionar visualmente cada pantalla. |

### 3.1 Protocolo de Lanzamiento con Orbit Play Helper (Cero `409 busy` / Sin Re-Emparejar tras Reinicios)
Enviar siempre las cabeceras `X-Orbit-Play-Client: 1` y `Authorization: Bearer <key>`, con cuerpo POST vacío `b""` (nunca `{}`):
- **Trust Key Persistente:** Usar `tok["key"]` de `~/.orbit-play-token.json` (`0600`) como credencial Bearer (NO el `token` efímero de sesión). La trust `key` sobrevive a reinicios completos de la PS5 sin pedir de nuevo código de 6 dígitos.
1. `GET /v1/session` → extraer `proof` (reintentar 1 s si responde `409 busy` mientras expira un lease previo).
2. `POST /v1/session` con cabecera `X-Orbit-Play-Review: <proof>` → `200 {"state": "active"}`.
3. `POST /v1/games/<TITLE_ID>/launch` con cabecera `X-Orbit-Play-Review: <proof>` → `200 {"state": "started"}`.
4. **Llamar inmediatamente `POST /v1/session/end`** con cabecera `X-Orbit-Play-Review: <proof>` → `200 {"state": "released"}` para que reinicios posteriores adquieran sesión en 0 ms.

### 3.2 Ciclo Estándar de Prueba Autónoma y Reglas de Reposo / Panic
```text
1. Subir /data/<port>/exit.flag por FTP -> esperar 5 s
2. Borrar banderas viejas + subir nuevo eboot.bin / dkb.ini por FTP (~100 MiB/s)
3. Lanzar <TITLE_ID> vía Orbit Play Helper (GET session -> POST session -> POST launch -> POST session/end)
4. Esperar arranque -> subir snap.flag -> bajar snap.png e inspeccionar visualmente título/UI/fuentes
5. Si el DualSense está dormido, enviar pulso inocuo de despertar (ej. `R3 50`) + esperar 0.7 s para que el keepalive virtual de 15 s registre el mando antes de enviar `CROSS`/`STICK_L`/`TRIANGLE`/`0x100008`
6. Subir snap.flag tras cada transición -> inspeccionar cada PNG + logs/frametime/dmem_free/fmem_free
7. Regla Post-Panic: Si la PS5 sufre un kernel panic y reinicia, descargar SIEMPRE `/data/<port>/logs/*.log` por FTP ANTES de relanzar el juego para conservar el log previo al fallo.
```

---

## 4. Protocolo de Caché de Shaders (0 Misses Offline)

Dado que la PS5 no puede lanzar subprocesos locales de traducción (`fork`/`exec`), seguir siempre este flujo en dos etapas:

1. **Etapa 1 — Pre-Traducción Offline de Semilla (PC Host):**
   - Extraer todos los shaders NVN/NVN2 del volcado local (`seed-nvn2.bin`).
   - Ejecutar la preparación bloqueada a las capacidades reales de PS5 (`docs/ps5_vk_caps.json`: `f64=1, sbuf=0, sg=64,32,32,64, gather=8`).
   - Empaquetar en `shader-cache.pack` + `shader-prepared.bin`, subir a `/data/<port>/shader-cache/` y fijar `xlate_id` en `dkb.ini`.
2. **Etapa 2 — Descubrimiento Remoto en Vivo (Solo Desarrollo) → Bloqueo 100% Offline:**
   - Las semillas asumen texturas `2D` por defecto; fuentes UI, arreglos `2D-array`, texturas 3D/cube y variantes dinámicas faltarán la primera vez en ejecución.
   - Habilitar en `plat_child_start()` un transporte TCP controlado por archivo (`/data/<port>/dkb_xlate` con contenido `tcp://<host>:<port>`) usando un puerto LAN ya abierto (nunca debilitar el firewall del host) hacia `dkb_xlate --serve` en PC; cada `.spv` + `.res.json` devuelto se guarda permanentemente en `/data/<port>/shader-cache/`.
   - Recorrer de forma autónoma arranque → menús → título → gameplay 3D → pausa → menú overlay → mapa.
   - **Compuerta de Verificación Offline:** Detener el servidor en PC, **borrar `/data/<port>/dkb_xlate` de la PS5**, relanzar, jugar el recorrido completo y exigir:
     ```bash
     grep -c "translation failed\|translator unavailable" dkb.log  # DEBE SER 0
     ```

---

## 5. Compuerta Multi-Resolución y Pre-Commit

Antes de etiquetar o publicar cualquier hito:
1. **Prueba en Consola Real 1080p (`1920x1080 @ 60Hz`):** `0` shader misses offline, `0` crashes, verificación visual de título + menús + gameplay 3D + menú overlay (`PS5 RECOMP`) + prompts PlayStation, registrando `mean fps`, `1% low`, `dmem_free` y `fmem_free` (`floor_ok=1`).
2. **Prueba en Consola Real 1440p (`2560x1440 @ 60Hz`):** Verificar modo nativo `VK_KHR_display 2560x1440`, captura PNG completa y telemetría de memoria/FPS.
3. **Suite Automatizada e Higiene Legal:**
   - `pytest -q` → **100% PASS**.
   - Auditoría de nombres y copyright → cero tokens ajenos, cero archivos de juego/claves/portadas en Git o AppImage.
   - Repo upstream `git status` → **100% limpio**.
   - `ps5-native-tool self --inspect` → `integrity: valid`, `0` símbolos `U` sin resolver.
   - Sincronización dual limpia (`git push all main --tags`).

---

## 6. Portada 4K en Menú PS5 (`shadowmount`), Saves por Usuario y Estándar del AppImage

1. **Fondo 4K del Menú PS5 (`shadowmount` — Esquema Exacto de 4 Archivos):**
   - `shadowmount` copia `/data/homebrew/<TITLE_ID>/sce_sys/` → `/user/appmeta/<TITLE_ID>/`.
   - PS5 ShellUI muestra el fondo 4K completo **solo** cuando `sce_sys/` incluye `pic0.dds` y `pic1.dds` en **`3840x2160` `DX10` `DXGI_FORMAT_BC7_UNORM` (`dxgi_fmt=98`, `8,294,548` bytes exactos)** junto con `icon0.png` (`512x512`) y `param.json` (sin dejar `pic0.png`/`pic1.png` en conflicto en `appmeta`). Reutilizar `builder/bc7_dds.py` directamente.
2. **Partidas Guardadas Independientes por Usuario PS5:**
   - Consultar `sceUserServiceGetInitialUser(&uid)` al arrancar y aislar las partidas en `/data/<port>/saves/user_<uid_hex>/` para que cada perfil de PS5 tenga sus propios saves.
3. **Disciplina de `FMEM` (`720 MiB`):**
   - Registrar siempre tanto `dmem_free` como `fmem_free` en el watchdog. Vigilar que `fmem_free` mantenga margen (`>= 100 MiB`) en transiciones entre modos y pruebas a 1440p.
4. **Estándar del Builder AppImage e Higiene del Repositorio:**
   - Reutilizar la base de `dkb-ps5-recomp/builder/`: interfaz PyQt6 Obsidian & Gold (bilingüe ES/EN), soporte unificado de **Carpeta O Archivo** (`.nup`/`.nx`/`.xci`/`.nsp`/`.zip`/`.7z`/`.tar*`), generador 4K `BC7_UNORM` integrado (`builder/bc7_dds.py`), ruta de salida escribible en modo AppImage (nunca `/tmp/.mount_*`), despliegue FTP save-safe, documentación **100% bilingüe ES + EN** (`README.md`, `CREDITS.md`, `LICENSE`, `docs/`) y **cero rutas personales hardcodeadas ni archivos con derechos de autor** (compuerta `git grep` + `pytest` antes de cada push/release).

---

## 7. Matriz de Escenarios de Recompilación (Hacia un Template Universal)

No todos los juegos de Switch 1 / Switch 2 comparten el mismo recompilador ni el mismo motor. Antes de escribir código de porteo, clasificar el proyecto en uno de estos 3 escenarios y aplicar su receta específica:

| Escenario | Ejemplo de Referencia | Lifter / Enlace en PS5 | Capa Gráfica y Shaders | Retos Críticos en PS5 Fat/Slim |
|---|---|---|---|---|
| **A. Upstream Monolítico (`platform/platform.h`)** | *Donkey Kong Bananza* (`dkb-pc-recomp`) | `recomp/gen.py` → `*.o` enlazados estáticamente en `eboot.bin` | `dkb` Vulkan nativo + `dkb_xlate` (`shader-cache.pack` + TCP bridge en dev) | `DKB_SHADOW=0` (UMA), DMEM zeroing en VA temporal privada, `VK_KHR_display`. |
| **B. Upstream `SwitchRecomp` / Unreal Engine 5** | *Orbitals* (`Dimi-Sama/OrbitalsPCRecomp`, AGPL-3.0) | `switchrecomp.py --no-build` → `code_*.c` + `module.c` enlazados vía **`swr_module_static`** (sin `dlopen`) | `runtime/nvn/` (`libnvn.a` Vulkan 1.3) + `tools/nxshader/nxs_prepare.py` (IoStore `.utoc`/`.ucas` + Kraken `ooz` + `.NET 10` `dmsh_xlate.dll` + `spirv-val`) | **Presión FMEM (`696 MiB`):** evitar `avoid = DEVICE_LOCAL` en staging/writeback (`256+256 MiB` → reducir y permitir DMEM UMA); limitar pila de hilos guest (`64 MiB` → `2–4 MiB`); páginas host de **16 KiB** (`PAGE=16384` en `vk_mem.c`/Win32 shim); resolver símbolo duplicado `swr_interp_entry` y enlazar `swr_dynamic_calls` estáticamente; respetar `NOTICE.txt` (pantalla `SwitchRECOMP (c) 2026 MZ Labs`). |
| **C. Sin Repo PC Previo (Desde Cero)** | Cualquier volcado nuevo sin port PC | Auditar primero con `scripts/preflight_audit.py` + inspección de `.text` descomprimido e imports `nn::*` | Verificar si usa NVN1, NVN2 o Vulkan; si `.text > 80 MB` (UE5) o hay `nn::async`/`nn::socket`/`movie::VideoDecoder` sin shims, ejecutar Fase 0/1 go/no-go antes de invertir en shaders. | Presupuesto `FMEM` para `eboot.bin` grande, cobertura de servicios `nn::*`, formato de shaders del motor (IoStore, `.bnsh`, Unity IL2CPP). |

### 7.1 Trampas Recurrentes al Portar Runtimes Linux → PS5 FreeBSD SDK
1. **Enlace Estático sin `dlopen`:** En PS5 homebrew ELF no se usa `dlopen("<Game>_code.so")`. Enlazar el módulo recompilado directamente en `eboot.bin` (`swr_module_static`), exponer tablas de hooks (`swr_dynamic_calls`) por símbolo débil y resolver `vk_icdGetInstanceProcAddr` directamente desde `libvulkan_radeon.ps5.a` (sin `dlopen("libvulkan.so.1")`).
2. **Páginas de 16 KiB y Semántica de Memoria FreeBSD:** PS5 usa páginas de **16 KiB** (`16384` B, alineación `VK_EXT_external_memory_host = 16384`), no 4 KiB. Además, FreeBSD **no** tiene `MAP_NORESERVE` ni `MAP_FIXED_NOREPLACE` (usar `MAP_FIXED | MAP_EXCL` o `sceKernelReserveVirtualRange` + DMEM demand-commit) y `MADV_DONTNEED` en FreeBSD **no limpia a cero** como en Linux (usar `memset` o re-mapear en VA privada).
3. **Señales y `ucontext_t`:** En FreeBSD/PS5 los registros están en `uc->uc_mcontext.mc_rip`, `mc_rsp`, `mc_rbp`, `mc_err` (nunca `gregs[REG_RIP]` de glibc).
4. **Hilos y Syscalls Linux:** Sustituir `syscall(SYS_gettid)` por `pthread_getthreadid_np()`, `pthread_setname_np` por `pthread_set_name_np` (`<pthread_np.h>`), y eliminar `/proc/self/maps`, `/proc/self/exe` y `SYS_process_vm_readv` (sustituir `VirtualQuery` por rastreo interno o `sceKernelVirtualQuery`).
5. **Pila de Hilos Guest vs `FMEM` (`696 MiB`):** Runtimes de PC que piden `64 MiB` de stack por hilo guest agotan `FMEM` con apenas 10 hilos. Limitar el stack pthread en PS5 a `2–4 MiB`.
6. **Subgroups en PS5 `RADV NAVI21`:** `docs/ps5_vk_caps.json` confirma `subgroup = [64, 32, 32, 64]` (VS/GS a 64 lanes, FS/CS fijables a 32 lanes). Auditar siempre si el corpus de shaders del juego usa operaciones de subgroup en VS/GS.
7. **Rutas Windows `\` vs POSIX `/` y `ftpsrv`:** Normalizar `\` → `/` en **todas** las utilidades de archivos (`DeleteFileA`, `MoveFileExA`, `GetFileAttributesA`, `fopen`, `mkdirs`). En `ftpsrv` de PS5, usar `LIST` en lugar de `NLST` (que devuelve `502 Command not recognized`).
8. **Licencias de Upstream (AGPL-3.0 / GPL-3.0):** Al portar proyectos AGPL-3.0 como *SwitchRecomp / OrbitalsPCRecomp*, preservar íntegramente `NOTICE.txt`, los avisos legales requeridos (Sección 7(b), ej. splash `SwitchRECOMP (c) 2026 MZ Labs`) y documentar el origen exacto en `CREDITS.md` y `LICENSE`.
9. **Colisión PIE `0x400000` vs `CODE_BASE = 0x08000000` en Juegos Grandes (UE5):** En PS5 el `eboot.bin` PIE carga en `0x400000` (`4 MiB`). Si el ejecutable recompilado supera `124 MiB` (ej. *Orbitals* `.text` AArch64 `118 MB`), colisionará con `AS_BASE = 0x08000000` (`128 MiB`) en modo *identity-mapped*. **Solución:** relocalizar `CODE_BASE` y `AS_BASE` a `0x40000000` (`1 GiB`) — los NSO de Switch son PIC/ASLR y todos los hooks relativos a `mod->base` siguen intactos, dejando `1,020 MiB` libres para `eboot.bin`.
10. **Empaquetado Indexado de Cachés de Shaders (`NXSPACK1`):** Subir 45,000+ archivos sueltos (`.spv`/`.json`) por FTP a un directorio plano UFS de PS5 tarda >15 min y penaliza los lookups. Empaquetarlos en un único archivo ordenado con cabecera + tabla de 40 B/entrada (`orbitals_shaders.pack`, búsqueda binaria O(log N) + `pread()`) reduce el despliegue FTP a ~25 s y los lookups a `<0.05 ms`.
11. **ABI `wchar_t` de 16 bits y `sigsetjmp` en Clang PS5:** `x86_64-sie-ps5` usa `sizeof(wchar_t) == 2` (UTF-16LE como Windows). Para lecturas protegidas tipo `NVN_GUARDED`, usar `sigsetjmp`/`siglongjmp` en lugar de `__builtin_setjmp` + registros `ucontext_t` para evitar dependencias del layout interno de GCC/Clang.
12. **Orden de Despliegue `shadowmount` (Evitar `409 game_failed`):** Nunca subir `sce_sys/param.json` a `/data/homebrew/<TITLE_ID>/` antes de que exista `eboot.bin`. `shadowmount` escanea cada ~15 s y tras 2 intentos sin `eboot.bin` marca `[SKIP] mount/register retry limit reached (2/2)`. Subir siempre `eboot.bin` primero (o preparar en carpeta oculta `.TITLE_ID_staging` y renombrar atómicamente).
13. **Límite de `eboot.bin` vs `flexibleMemorySize` en Juegos Grandes UE5/Switch 2:** En PS5, los segmentos `PT_LOAD` de `eboot.bin` (`.text`, `.rodata`, `.data`, `.bss`, `.rela.dyn`) consumen Flexible Memory (`FMEM`). Si `MemSiz` supera `flexibleMemorySize` (ej. `794 MiB > 720 MiB`), el cargador SELF paniquea y apaga la consola antes de ejecutar `main()`.
    - Elevar `kernel.flexibleMemorySize` en `sce_sys/param.json` al techo PS5 de **`1073741824` (`1 GiB`)** — verificado empíricamente en FW `13.59` (`fmem_free = 981 MiB`, `dmem_free = 11,708 MiB`).
    - Para binarios SwitchRecomp/UE5 (`> 100 MiB` de `.text` AArch64): stagear `cpu.h` con memoria identidad (`MP(a) = ((u8*)(uintptr_t)(u64)(a))`, sin registro `M` ni trampolín wrapper en `SWR_FN`, y sin `always_inline` en `SWR_INLINE`) + compilar `code_*.c` con **`-Oz -fno-asynchronous-unwind-tables -fno-unwind-tables`** (reduce `.text + .rodata + .eh_frame` en **`-28.1%`**, mantiene `.text < 512 MiB` y elimina `~80 MiB` de tablas de salto).
    - Descargar tablas estáticas masivas (`ENT_ADDR`/`ENT_PTR` `.bss` → `calloc()` en DMEM; `ENT_OFF`/`ENT_FN` `.rodata` → archivo externo `ent_table.bin` leído en DMEM al arranque) ahorrando otros **`-85+ MiB`** de FMEM.
14. **Mapa Empírico de Direcciones Virtuales (VA) PS5 FW `13.59` y Troceado `<= 16 GiB`:** `ps5_vrange_reserve_at` / `sceKernelReserveVirtualRange` rechaza reservas contiguas `> 16 GiB` (`0x80ff0101`). Además, en FW `13.59` están ocupados `[0,1)G` (`eboot.bin`), `[2,12)G` (OS/PRXs y ventana 32-bit RADV `[8,12)G`), `[16,64)G` (`any` hint en `16G`, pila en `31.7G`, PRXs `[32,48)G`), `[128,144)G` (`libps5platform` heap) y `[256,512)G` (RADV VRAM). Para runtimes con memoria identidad (`g_identity_mem=1`), usar la disposición verificada de **3 ventanas** (`129 GiB` en `AS_SIZE = 256 GiB`): `W1 [1,2)G` (código), `W2 [64,80)G` (heap Switch 2 `HEAP_BASE=0x1000000000`), `W3 [144,256)G` (alias `64 GiB` + pilas `4 GiB` + kernel `16 GiB`), marcando `[2,64)G` y `[80,144)G` como `MS_INACCESSIBLE`.
15. **Control HTTP de ShadowMount+ (`http://<PS5_IP>:10101/api/v1`):** Para resetear bloqueos de reintentos `(2/2)` o remontar tras actualizar `param.json` sin reiniciar la consola: `POST /api/v1/scan` con `{"reset_attempts":true}`, luego `POST /api/v1/games/mount` con `{"title_id":"PPSA99XXX"}` y verificación con `POST /api/v1/games/info`.
16. **Validación Smoke de ~20 MiB Antes de Lanzar un `eboot.bin` Grande:** En cualquier Title ID nuevo o juego `> 300 MiB`, probar primero un binario smoke de `~20 MiB` (runtime real + NVN + stub mínimo de `swr_module()`) para verificar en `< 10 s` `param.json`, `fmem_free`, reservas de VA y logs antes de subir el binario completo.
