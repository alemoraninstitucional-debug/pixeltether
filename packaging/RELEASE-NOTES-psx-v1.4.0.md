**PCSX-ReARMed link core 1.4.0 for PixelTether 0.10.x: pre-release, AI-generated, tested on PC only (not yet on a console or phone). / Núcleo de enlace PCSX-ReARMed 1.4.0 para PixelTether 0.10.x: pre-release, generado con IA, probado solo en PC (aún no en consola ni celular).**

## English

- **No more "different core" refusals:** the core now ships its own PCSX-ReARMed build (installed next to it as
  psx_pixeltether_stock.so; the firmware's own emulator is never touched), built from the same source as the phone
  app's, so every console and phone reports the same emulator version. PixelTether v0.10.16 installs it; with an older
  app the core falls back to the firmware's emulator as before.
- **New: PlayStation link play**, 2 players, console to console or in a phone room. Same game file on both (the game is identified without reading the whole disc). Same BIOS on both, or the built-in HLE BIOS. Devices must use the same recompiler: 64-bit consoles and phones play together; a 32-bit console is refused with a clear message. **R3 = link** (L2/R2 are game buttons). Digital pad for now.
## Español

- **Se acabaron los rechazos por "núcleo distinto":** el núcleo ahora trae su propio PCSX-ReARMed (se instala a su lado como
  psx_pixeltether_stock.so; el emulador del firmware nunca se toca), compilado de la misma fuente que el de la app
  del celular, así que todas las consolas y celulares tienen la misma versión del emulador. PixelTether v0.10.16 lo
  instala; con una app anterior el núcleo usa el emulador del firmware como antes.
- **Nuevo: enlace de PlayStation**, 2 jugadores, entre consolas o en la sala de un celular. El mismo archivo de juego en ambos (el juego se identifica sin leer el disco entero). La misma BIOS en ambos, o la BIOS HLE incluida. Los equipos deben usar el mismo recompilador: consolas de 64 bits y celulares juegan juntos; una consola de 32 bits se rechaza con un mensaje claro. **R3 = enlace** (L2/R2 son botones del juego). Por ahora, control digital.
