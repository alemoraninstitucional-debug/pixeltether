**N64 OpenGL 1.6.3 for PixelTether: pre-release, AI-generated, tested on PC and with a console's software in an emulator and run on an RG34XX-SP (H700, muOS): its owner reports much better emulation and no input lag. No figures yet; not tried on an R36S, nor linked on a console. / N64 OpenGL 1.6.3 para PixelTether: pre-release, generado con IA, probado en PC, con el software de una consola en un emulador y en una RG34XX-SP (H700, muOS): su dueño informa de una emulación mucho mejor y sin input lag. Aún sin cifras; sin probar en una R36S ni en enlace entre consolas.**

## English

- **Much less waiting for each picture.** On Mali, 1.6.1 left each picture in memory that is slow to read: on a RG34XX-SP with PS1 OpenGL the frontend took about 45 ms to collect one, and games ran at about 40 % speed there. Pictures now go to fast memory; if reading is slow all the same, the core changes to another way by itself. In both Pickles and RetroArch.
- **RetroArch no longer closes when a game starts.** RetroArch (its SDL) replaced the handler the N64 emulator needs; it is put back. Seen and fixed with a console's own RetroArch in an emulator, with the OpenGL core; the Vulkan core shares the code.
- **Controls are not delayed without need.** *Even Out Slow Frames* took the wait for the sound for slow work, and could run 2 or 3 frames ahead for nothing.
- **A log for reports:** *PixelTether: Write Logs* (off by default) now also writes `PixelTether-n64gl-debug.txt` next to the game: each step of the start, errors of the GPU, and where it crashed.
- The emulation is the same: it links with 1.6.0 and 1.6.1. Install it with *Cores > Install and update cores*. No governor is touched.

## Español

- **Mucha menos espera por cada imagen.** En Mali, la 1.6.1 dejaba cada imagen en una memoria lenta de leer: en una RG34XX-SP con PS1 OpenGL, el frontend tardaba unos 45 ms en recoger una, y ahí los juegos iban a un 40 % de velocidad. Ahora van a memoria rápida; si aun así la lectura es lenta, el núcleo cambia solo a otro método. En Pickles y en RetroArch.
- **RetroArch ya no se cierra al empezar un juego.** RetroArch (su SDL) reemplazaba el gestor que necesita el emulador de N64; ahora se vuelve a poner. Visto y corregido con el RetroArch de una consola en un emulador, con el núcleo OpenGL; el de Vulkan comparte el código.
- **Los controles no se retrasan sin necesidad.** *Even Out Slow Frames* tomaba la espera del sonido por trabajo lento, y podía ir 2 o 3 fotogramas por delante para nada.
- **Un registro para avisar de fallos:** *PixelTether: Write Logs* (apagado por defecto) ahora también escribe `PixelTether-n64gl-debug.txt` junto al juego: cada paso del arranque, errores de la GPU y dónde se cerró.
- La emulación es la misma: enlaza con 1.6.0 y 1.6.1. Se instala con *Cores > Instalar y actualizar cores*. No se toca ningún gobernador.
