**PixelTether Link (Snes9x) 1.1.0 for PixelTether 0.8.x: pre-release, AI-generated, not run on a physical console yet. / PixelTether Link (Snes9x) 1.1.0 para PixelTether 0.8.x: pre-release, generado con IA, aún sin probar en una consola física.**

## English

This release only updates the PixelTether Link (Snes9x) core (SNES / Super Famicom). The app is unchanged: open
*Status & diagnostics > Check for update* and it offers this core alone (download, checks and rollback by the app).
The zip below is for a manual install.

### What's new
- **Link button moved from L2 to R2.** **R2** is now the link button in every PixelTether core (gpSP, Gambatte, and
  the NES / SNES / Neo Geo link cores), with the same behavior L2 had: not linked → start waiting (the game pauses);
  waiting → cancel; linked → end the link on both consoles. One press is one action.
- **Why:** N64 games use L2 as the Z trigger on these handhelds, so R2 is the one link button that can be the same in
  every present and future core.
- **Fast forward moved from R2 to L2.** Holding **L2** fast-forwards the game only when there is no link. While a link
  is starting or active, fast forward is off and RetroArch's own fast-forward hotkey is blocked; it comes back when
  the link ends.
- **Messages and protection rules.** On-screen messages now say *"R2 = cancel"* / *"press R2 on the other console
  too"* (Spanish: *"R2 = cancelar"* / *"pulsa R2 también en ella"*). Save states, load state, cheats and reset work
  normally with no link; during a link they end the link on both consoles first, then run (unchanged).
- **Update both consoles.** Older cores (gpSP/Gambatte 1.1.x, NES/SNES/Neo Geo link cores 1.0.x) still use L2. Mixed
  versions still link; only the button differs per console.
- **R2 does nothing?** The game must be running on the *PixelTether Link (Snes9x)* core, not on Snes9x itself. On
  ArkOS / dArkOS a core chosen for one game in EmulationStation (per-game emulator/core setting) overrides it: set that
  game back to the default core or pick *snes_pixeltether*.

### Evidence
Tested on PC (x86_64) with the link test harnesses; not yet tested on a console.

### Files
| File | What it is for |
|---|---|
| `PixelTether-snes-v1.1.0-core.zip` | the link core (aarch64 + armhf, glibc >= 2.28) and its .info, for manual install |
| `PixelTether-snes-v1.1.0-Source.zip` | source code snapshot (GPL-2.0 corresponding source) |

## Español

Esta versión solo actualiza el core PixelTether Link (Snes9x) (SNES / Super Famicom). La app no cambia: abre
*Diagnóstico y estado > Buscar actualización* y te ofrecerá solo este core (la app lo descarga, lo comprueba y puede
deshacerlo). El zip de abajo es para instalarlo a mano.

### Novedades
- **El botón de enlace pasa de L2 a R2.** **R2** es ahora el botón de enlace en todos los cores de PixelTether (gpSP,
  Gambatte y los cores de enlace de NES / SNES / Neo Geo), con el mismo comportamiento que tenía L2: sin enlace →
  empieza a esperar (el juego se pausa); esperando → cancela; enlazado → termina el enlace en las dos consolas. Una
  pulsación es una acción.
- **Por qué:** los juegos de N64 usan L2 como gatillo Z en estas portátiles, así que R2 es el único botón de enlace
  que puede ser el mismo en todos los cores actuales y futuros.
- **El avance rápido pasa de R2 a L2.** Mantener **L2** activa el avance rápido solo cuando no hay enlace. Mientras el
  enlace se inicia o está activo, el avance rápido queda apagado y el atajo propio de avance rápido de RetroArch queda
  bloqueado; vuelve cuando termina el enlace.
- **Mensajes y reglas de protección.** Los mensajes en pantalla ahora dicen *"R2 = cancelar"* / *"pulsa R2 también en
  ella"* (en inglés: *"R2 = cancel"* / *"press R2 on the other console too"*). Guardar estado, cargar estado, trucos y
  reset funcionan con normalidad sin enlace; durante un enlace terminan el enlace en las dos consolas primero y luego
  se ejecutan (sin cambios).
- **Actualiza las dos consolas.** Los cores anteriores (gpSP/Gambatte 1.1.x, cores de enlace de NES/SNES/Neo Geo
  1.0.x) siguen usando L2. Las versiones mezcladas siguen enlazando; solo cambia el botón en cada consola.
- **¿R2 no hace nada?** El juego debe correr con el core *PixelTether Link (Snes9x)*, no con Snes9x directamente. En
  ArkOS / dArkOS, un core elegido para un juego en EmulationStation (ajuste de emulador/core por juego) lo reemplaza:
  vuelve ese juego al core por defecto o elige *snes_pixeltether*.

### Evidencia
Probado en PC (x86_64) con los arneses de pruebas de enlace; aún no probado en una consola.
