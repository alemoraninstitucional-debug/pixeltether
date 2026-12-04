# Auditoría inicial de v0.6 (base de v0.7)

Hallazgos reproducidos sobre el árbol v0.6 antes de empezar v0.7. Solo se listan los que se
comprobaron con una herramienta o una prueba; lo no comprobado se marca como tal.

| # | Hallazgo | Cómo se comprobó | Gravedad | Estado v0.7 |
|---|---|---|---|---|
| 1 | gpSP y Gambatte compilados con el glibc del host (Ubuntu 24.04): exigían **GLIBC_2.38**; ArkOS trae 2.30, AmberELEC 2.36 | `objdump -T` sobre los `.so` | P0: el core no carga en esos firmwares | Corregido: chroot Debian buster (gcc 8.3, glibc 2.28) → máximo 2.27 (arm64) / 2.28 (armhf) |
| 2 | Con glibc < 2.34 un hilo creado desde un segundo espacio `dlmopen` provoca un fallo (pt_duo en un solo proceso) | pt_duo bajo QEMU con el sysroot glibc 2.28: exit 139 | Solo arnés | Arnés con modo `PROC=1` (una consola por proceso, como en hardware real) |
| 3 | Con glibc < 2.34 los espacios `dlmopen` no se reutilizan y el TLS estático se agota tras ~11 sesiones (“cannot allocate memory in static TLS block”) | `tests/pt_nsloop.c` en glibc 2.28 (falla en la iteración 11) frente a 2.39 (reutiliza lmid=1) | P0: tras unas cuantas reconexiones la GBA oculta deja de abrirse | Corregido: la copia oculta se “aparca” (ver MEMORY-MANAGEMENT.md) |
| 4 | Segmento `.jit` RWX estático en arm64 | `readelf -lW` (LOAD RWE) | Media (W^X) | Documentado; se mantiene (ver KNOWN-ISSUES.md) |
| 5 | Protocolo de réplica sin autenticación: cualquier equipo de la red podía enviar entradas, NACK o balizas | Lectura de `replica_net.c`; prueba `fuzz` | P0 | Corregido: etiqueta HMAC por trama/datagrama, clave de emparejamiento |
| 6 | Sockets en `0.0.0.0` y baliza por broadcast siempre | Lectura de `udp_bind`/`tcp_listen` | Media | Corregido: enlace a `local_ip` si el servicio la da |
| 7 | Sin límites por tipo de mensaje (solo 1 MiB global) ni de tamaño de ROM | Lectura de `next_msg` | Media | Corregido: límites por tipo, ROM ≤ 32 MiB, estado ≤ 1 MiB |
| 8 | Durante Cable Link: trucos y `gpsp_sprlim` sin bloquear; avance rápido, cámara lenta y rebobinado no detectados; reset terminaba la sesión | Lectura de `libretro.c` | P0 (§13) | Corregido: CABLE-LINK-PROTECTION.md |
| 9 | Texto de desconexión distinto del exigido | Lectura de `text()` | Baja | Corregido |
| 10 | El arnés podía dejar una “consola B” huérfana que bloqueaba las pruebas | Prueba colgada 20+ min | Solo arnés | Corregido con `PR_SET_PDEATHSIG` |

No verificado en esta auditoría (requiere hardware): comportamiento real en cada firmware,
rendimiento Wi-Fi Direct, determinismo entre ARM32 y ARM64 en consolas físicas.
