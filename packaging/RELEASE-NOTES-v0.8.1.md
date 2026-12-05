**PixelTether v0.8.1: pre-release, AI-generated, being tested on real consoles. / Pre-release, generado con IA, en pruebas en consolas reales.**

## English

v0.8.1 is a fix release on top of v0.8.0, driven by the first field reports. Since v0.8.0 the app can update itself
(*Status & diagnostics > Check for update*); v0.8.0 stays available.

Evidence: everything below was checked on PC (local), with ARM builds under QEMU, with simulated firmware / sysfs
trees and loopback networking. **Nothing new in v0.8.1 has run on a physical console yet**, and nothing has run on a
real R36S.

### Downloads

| File | What it is for |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Already includes both cores. |
| `PixelTether-v0.8.1.muxapp` | muOS app. Already includes both cores. |
| `PixelTether-v0.8.1-gpSP-core.zip` | gpSP link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.1-Gambatte-core.zip` | Gambatte link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.1-Source.zip` | source code snapshot |

### Field result that led to this release
gpSP link play worked between an RG353V (dArkOS) and an RG35XX-H (stock muOS Device Link, PixelTether core): sessions
of about 4 and 2 minutes, no divergence, v0.8.0's R2 link button working. In one cable direction (RG353V OTG giving
power into the RG35XX-H DC port) the link kept dropping; the other direction was stable. A Gambatte link that closed
after about 10 s was closed on purpose by the tester (no 10 s timeout exists in the core).

### What's new
- **L2 is the link button in both cores; R2 is free again.** The v0.8.0 R2 link hotkey is gone from gpSP: R2 now
  reaches RetroArch and the game unchanged, so a fast-forward binding on R2 works again. **L2** starts the link (and
  sets the link mode if needed), cancels the wait, or ends the link on both consoles, in gpSP **and** Gambatte. While
  waiting, the game pauses. Fast-forward while linked still ends the link first, as before.
- **Gambatte logs say why a link closed** (L2, the other console, save/load state, fast-forward, menu or pause, link
  mode off, timeout, errors), write a stats line every 30 s and the link options, and both consoles exchange their
  game identity: the log says *same game on both consoles*, and the screen warns *The other console is running a
  different game: <name>*. A v0.8.0 Gambatte core on the other side still links (it only skips the identity check).
- **The cable keeps dropping**: when the other console appears on the bus and vanishes again within about 10 s, three
  times in a minute, the Cable screen says: *"The cable keeps dropping. Try it the other way round: plug this
  console's DC port into the other console's OTG port (let the other console give power)."* That cause is a
  **hypothesis**; the app never changes charge or regulator settings. After such a drop the console that was giving
  power waits about 5 s before switching sides, and the "extcon ignored for the ID pin" log line (561 times in one
  field log) is written once per session.
- **⚠️ R36S and RK3326 consoles with a legacy-wired port** (RG351 family, ODROID-GO Advance / Super, RGB10 / RGB20 /
  RK2020, K36, MagicX XU10 and clones): PixelTether detects them from read-only hardware facts, puts a yellow ⚠ badge
  on the Cable tile, and warns that two of them port to port may possibly burn the ports. On an R36S the Cable option
  becomes *USB cable (this console gives power)*: R36S OTG port (OTG adapter + USB-A to USB-C cable) to the other
  console's DC port; R36S to R36S by cable is not possible (use Wi-Fi with a USB adapter in each); the OTG port holds
  the cable or the Wi-Fi adapter, not both. *Diagnostics* shows the detected **Port type**. **Untested on R36S
  hardware.**
- **Pixelthe**, the bouncing purple handheld of the updater, is now the project mascot. It greets you on the
  Connection status screen, and a **scared Pixelthe** shows every cable warning as a popup (A = continue, B = back).
- **gpSP**: the session log shows the app version (`build=gpsp-pt0.8.1`); 0.8.0 and 0.8.1 gpSP cores still link
  (the compatibility label `gpsp-pt0.7/state<N>` did not change on purpose).
- **README**: Pixelthe logo, a table of contents, "⚠️ WARNING: R36S USERS", an install guide per firmware, cable and L2
  GIFs.

### Tester request: R36S and other RK3326 consoles
If you have an R36S or another RK3326 console, please open *Status & diagnostics > Diagnostics > Save full report* and
attach `pixeltether-diag.txt` (anonymised) to the compatibility thread; it shows the detected port type. If you try
*Cable > USB cable (this console gives power)* with an OTG adapter and a USB-A to USB-C cable into the other console's
DC port, tell us whether it worked. **Never connect two R36S by cable.**

---

## Español

v0.8.1 es una versión de arreglos sobre la v0.8.0, a partir de los primeros informes de campo. Desde la v0.8.0 la app
puede actualizarse sola (*Diagnóstico y estado > Buscar actualización*); la v0.8.0 sigue disponible.

Evidencia: todo lo de abajo se comprobó en PC (local), con compilaciones ARM bajo QEMU, con firmwares / sysfs
simulados y red local. **Nada nuevo de la v0.8.1 se ha ejecutado aún en una consola real**, y nada en una R36S real.

### Descargas

| Archivo | Para qué sirve |
|---|---|
| `pixeltether.zip` | app para PortMaster (la mayoría de firmwares). Ya incluye los dos cores. |
| `PixelTether-v0.8.1.muxapp` | app para muOS. Ya incluye los dos cores. |
| `PixelTether-v0.8.1-gpSP-core.zip` | solo el core de enlace gpSP (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8.1-Gambatte-core.zip` | solo el core de enlace Gambatte (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8.1-Source.zip` | copia del código fuente |

### Resultado de campo que motivó esta versión
El enlace gpSP funcionó entre una RG353V (dArkOS) y una RG35XX-H (Device Link de muOS de serie, core de PixelTether):
sesiones de unos 4 y 2 minutos, sin divergencias, el botón R2 de la v0.8.0 funcionando. En un sentido del cable (el
OTG de la RG353V dando energía al puerto DC de la RG35XX-H) el enlace se cortaba una y otra vez; en el otro sentido
era estable. Un enlace Gambatte que se cerró a los 10 s lo cerró el tester a propósito (el core no tiene ningún límite
de 10 s).

### Novedades
- **L2 es el botón del enlace en los dos cores; R2 vuelve a estar libre.** El atajo R2 de la v0.8.0 desaparece de
  gpSP: R2 llega a RetroArch y al juego sin cambios, así que un avance rápido asignado a R2 vuelve a funcionar. **L2**
  inicia el enlace (y pone el modo de enlace si hace falta), cancela la espera o cierra el enlace en las dos consolas,
  en gpSP **y** Gambatte. Mientras espera, el juego se pausa. El avance rápido con el enlace activo sigue cerrando
  antes el enlace, como siempre.
- **Los registros de Gambatte dicen por qué se cerró el enlace** (L2, la otra consola, guardar/cargar estado, avance
  rápido, menú o pausa, modo de enlace apagado, tiempo agotado, errores), escriben una línea de estadísticas cada 30 s
  y las opciones del enlace, y las dos consolas intercambian la identidad del juego: el registro dice *same game on
  both consoles* y la pantalla avisa *La otra consola está ejecutando otro juego: <nombre>*. Un core Gambatte v0.8.0
  al otro lado sigue enlazando (solo se salta esa comprobación).
- **El cable se corta una y otra vez**: cuando la otra consola aparece en el bus y desaparece en unos 10 s, tres
  veces en un minuto, la pantalla de Cable dice: *"El cable se corta una y otra vez. Prueba al revés: conecta el
  puerto DC de esta consola al puerto OTG de la otra (que la otra consola dé la energía)."* Esa causa es una
  **hipótesis**; la app nunca cambia ajustes de carga ni reguladores. Tras un corte así la consola que daba energía
  espera unos 5 s antes de cambiar de lado, y la línea "extcon ignored for the ID pin" (561 veces en un registro de
  campo) se escribe una vez por sesión.
- **⚠️ R36S y consolas RK3326 con puerto de cableado heredado** (familia RG351, ODROID-GO Advance / Super, RGB10 /
  RGB20 / RK2020, K36, MagicX XU10 y clones): PixelTether las reconoce con datos de hardware de solo lectura, pone una
  insignia amarilla ⚠ en el icono Cable y avisa de que dos de ellas puerto a puerto posiblemente quemen los puertos.
  En una R36S la opción de Cable pasa a ser *Cable USB (esta consola da energía)*: puerto OTG de la R36S (adaptador
  OTG + cable USB-A a USB-C) al puerto DC de la otra consola; R36S con R36S por cable no es posible (usa Wi-Fi con un
  adaptador USB en cada una); el puerto OTG lleva el cable o el adaptador Wi-Fi, no los dos. *Diagnóstico* muestra el
  **Tipo de puerto** detectado. **Sin probar en una R36S real.**
- **Pixelthe**, la consolita morada que salta en el actualizador, es ahora la mascota del proyecto. Te saluda en la
  pantalla de Estado de la conexión, y un **Pixelthe asustado** muestra cada aviso del cable en una ventana (A =
  continuar, B = atrás).
- **gpSP**: el registro de sesión muestra la versión de la app (`build=gpsp-pt0.8.1`); los cores gpSP 0.8.0 y 0.8.1
  siguen enlazando (la etiqueta de compatibilidad `gpsp-pt0.7/state<N>` no cambió a propósito).
- **README**: logo de Pixelthe, índice, "⚠️ ADVERTENCIA: USUARIOS DE R36S", guía de instalación por firmware, GIF del
  cable y de L2.

### Petición a testers: R36S y otras consolas RK3326
Si tienes una R36S u otra consola RK3326, abre *Diagnóstico y estado > Diagnóstico > Guardar informe completo* y
adjunta `pixeltether-diag.txt` (anonimizado) al hilo de compatibilidad; muestra el tipo de puerto detectado. Si
pruebas *Cable > Cable USB (esta consola da energía)* con un adaptador OTG y un cable USB-A a USB-C al puerto DC de la
otra consola, cuéntanos si funcionó. **Nunca conectes dos R36S por cable.**
