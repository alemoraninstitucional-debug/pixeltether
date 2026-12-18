**Melee patch 1.0.0 for PixelTether 0.10.x: EXPERIMENTAL, pre-release, AI-generated, tested on PC only (not run on any handheld). / Parche de Melee 1.0.0 para PixelTether 0.10.x: EXPERIMENTAL, pre-release, generado con IA, probado solo en PC (no se ha probado en ninguna portátil).**

## English

This is **not a game**: it is a replacement program file for the *Super Smash Bros. Melee* PortMaster port. It contains
no game data.

- **What you need first:** the Melee port installed with PortMaster (the build `portmaster-20261022-f95da42`; the patch
  only works with exactly that build) and **your own Melee US 1.02 disc image** (`GALE01`, `.iso` / `.gcm` / `.ciso` /
  `.rvz`) in the port's `melee/assets` folder. PixelTether never downloads, ships, reads or uploads the disc.
- **How to use it:** in the PixelTether app (v0.10.18 or newer) open *Cores* > *Super Smash Bros. Melee (PixelTether patch)* and press *Apply patch*. The app
  downloads this file, verifies it, keeps the original as `melee.aarch64.orig` and adds one line to `Melee.sh`. *Remove patch*
  puts everything back. If PortMaster updates the port, the app shows the patch as not applied.
- **A menu before the game starts:** play mode, screen format, controls (3 presets or your own mapping), stick dead zone
  and range, D-pad as stick, C-stick source, triggers, music / effects volume, performance level, FPS counter, rumble and
  an 8-second auto-start. If anything fails, the game starts exactly as stock.
- **Adaptive screen format (EXPERIMENTAL):** on 3:2 and 16:9 screens the 3D view is widened instead of leaving black bars
  (drawing only; the game itself stays 4:3). Things can pop in at the very edges and some menu backgrounds keep their
  borders.
- **Up to 4 players through the phone's Game room:** each console plays one port; the phone (PixelTether Room 0.4.25)
  hosts the room. *Link with a console (2P)* between two consoles uses the port's own lobby (press Z at the character
  select) for now.
- **Same result on every device:** the simulation no longer depends on how fast a console draws frames, and every build
  uses one portable math library, so consoles and phones in the same match stay in sync.
- **Tested:** the port's 39 host tests pass; the render-timing test (the same scripted match gives identical state
  hashes with and without stalled frames) passes on a PC with a real disc image; the Android and PortMaster builds and
  the PortMaster package test pass; the app accepts this release (download check, manifest, apply and remove on a fake
  PortMaster folder). **Not run on an H700, RK3326 or RK3566 handheld yet.**

## Español

Esto **no es un juego**: es un archivo de programa de reemplazo para el port de *Super Smash Bros. Melee* de PortMaster.
No contiene datos del juego.

- **Qué necesitas antes:** el port de Melee instalado con PortMaster (la versión `portmaster-20261022-f95da42`; el parche
  solo funciona con exactamente esa versión) y **tu propia imagen del disco de Melee US 1.02** (`GALE01`, `.iso` /
  `.gcm` / `.ciso` / `.rvz`) en la carpeta `melee/assets` del port. PixelTether nunca descarga, incluye, lee ni sube el
  disco.
- **Cómo usarlo:** en la app de PixelTether (v0.10.18 o más nueva) abre *Instalar y actualizar* > *Super Smash Bros. Melee (parche PixelTether)* y pulsa *Aplicar parche*.
  La app descarga este archivo, lo verifica, guarda el original como `melee.aarch64.orig` y agrega una línea a
  `Melee.sh`. *Quitar parche* lo deja todo como estaba. Si PortMaster actualiza el port, la app muestra el parche como no
  aplicado.
- **Un menú antes de empezar el juego:** modo de juego, formato de pantalla, controles (3 esquemas o tu propio mapeo), zona
  muerta y rango de los sticks, cruceta como stick, origen del C-stick, gatillos, volumen de música / efectos, nivel de
  rendimiento, contador de FPS, vibración y un inicio automático a los 8 segundos. Si algo falla, el juego arranca
  exactamente como el original.
- **Formato de pantalla adaptable (EXPERIMENTAL):** en pantallas 3:2 y 16:9 la vista 3D se ensancha en vez de dejar
  barras negras (solo el dibujo; el juego sigue siendo 4:3). Pueden aparecer objetos de golpe en los bordes y algunos
  fondos de menú conservan sus bordes.
- **Hasta 4 jugadores con la Sala de juego del celular:** cada consola juega un puerto; el celular (PixelTether Room
  0.4.25) hospeda la sala. *Enlazar con una consola (2P)* entre dos consolas usa por ahora el lobby propio del port
  (pulsa Z en la selección de personaje).
- **El mismo resultado en todos los equipos:** la simulación ya no depende de lo rápido que cada consola dibuje los
  cuadros y todas las compilaciones usan una misma biblioteca matemática portátil, así que consolas y celulares de una
  misma partida se mantienen sincronizados.
- **Probado:** pasan las 39 pruebas del port en PC; la prueba de tiempos de dibujo (la misma partida guionizada da
  idénticos hashes de estado con y sin cuadros detenidos) pasa en un PC con una imagen de disco real; pasan las
  compilaciones de Android y de PortMaster y la prueba del paquete de PortMaster; la app acepta esta versión
  (comprobación de la descarga, manifiesto, aplicar y quitar en una carpeta de PortMaster falsa). **Todavía no se ha
  probado en una portátil H700, RK3326 ni RK3566.**
