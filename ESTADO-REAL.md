# ESTADO-REAL — PixelTether v0.7 (2026-12-03)

"No inventar resultados." Cada fila indica el nivel MÁS ALTO de evidencia alcanzado.
Niveles: **impl** (código escrito) · **comp** (compila) · **local** (prueba en PC x86_64) ·
**QEMU** (prueba ARM en emulación user-mode) · **red-sim** (red por loopback / herramientas falsas) ·
**fw-sim** (árbol de firmware falso) · **firmware** (firmware real) · **físico** (consola real).

**Ninguna fila llega a firmware ni físico.** No hubo hardware disponible (B1).

| Componente | Nivel más alto | Evidencia |
|---|---|---|
| ABI ARM (gpSP arm64 GLIBC_2.27, armhf 2.28; Gambatte igual, GLIBCXX 3.4.21) | comp | `scripts/build_all.sh`, objdump |
| Puerta ABI del empaquetador (rechaza cores con glibc > variante) | local | `packaging/build_package.py` |
| gpSP "Two local GBAs" entre consolas, DRC en las 4 GBAs | QEMU + red-sim | `logs/t_sec/*reconnect*`, `bad=0` |
| Protocolo v2 (HMAC, límites, filtro de origen, session.json 0600) | QEMU + red-sim | fuzz 1392–1475 datagramas falsos, sesión sobrevive; clave errónea → "Connection not found." |
| Búfer de entrada 0/3/auto | local | buf0, buf3, bufauto (rtt ~200 µs → 1 frame) |
| Protección Cable Link: menú (400 ms) cierra en ambas | QEMU | escenario menu/reconnect |
| Funciones que alteran el juego cierran el enlace y luego se ejecutan | QEMU | savestate/loadstate/cheat/reset: enlace cerrado en 14–85 ms en ambas |
| `menu_pause_libretro` forzado y restaurado | local | `test_protection_apply.py` (19) |
| Memoria estable en 100 ciclos enlazar/desenlazar | local (x86_64), QEMU (solo invitado) | x86 +364 KiB; armhf +236 KiB; arm64 +372 KiB tras el ciclo 10 |
| Reconexión armhf con glibc 2.28 (fallo 139 corregido con `__ctype_init`) | QEMU | `logs/t_sec/armhf_reconnect.log` |
| Copia oculta sin vídeo/audio | impl + local | `GET_AUDIO_VIDEO_ENABLE = 0` → `suppress_video_output` |
| Gambatte Direct Link (autenticación, protección) | QEMU + red-sim | 271 pruebas × 5 compilaciones |
| App: menús EN/ES, emparejamiento, Wi-Fi Direct, USB, SoftAP, LAN | red-sim | 126 pruebas UI + 351 backend |
| Broker con lista cerrada de elevación | local | `test_elevate_allow_list` |
| Instalador: reemplazo en cualquier partición, copia, restauración, "Cores ya instalados" | fw-sim | `test_cores_replace.py` (21) |
| Kit de diagnóstico (redacta claves) | local | prueba de `pt_collect.sh` |
| Paquetes PortMaster / muOS / cores / fuente | local | `scripts/package_all.sh`, re-extracción, SHA256SUMS |

## Pendiente
- Pruebas físicas (H700, RK3326, RK3566, Miyoo, etc.): rendimiento de 4 GBAs con DRC, batería, temperatura.
- RetroArch real en dispositivo: pausa del menú, mensajes, `GET_THROTTLE_STATE`.
- Drivers reales de Wi-Fi Direct, SoftAP y USB gadget; rutas de firmware (salvo muOS por documentación).
- Pareja mixta ARM32 ↔ ARM64 en dos dispositivos; estudio W^X; resincronización tras divergencia.
- Bloqueo intermitente visto una vez bajo QEMU arm64 (1/383), no reproducido después.
