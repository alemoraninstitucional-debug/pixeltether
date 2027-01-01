**N64 Vulkan 1.6.3 for PixelTether: pre-release, AI-generated, tested on PC and run on an RG34XX-SP (H700, muOS): its owner reports much better emulation and no input lag. No figures yet; not tried on an R36S, nor linked on a console. / N64 Vulkan 1.6.3 para PixelTether: pre-release, generado con IA, probado en PC y en una RG34XX-SP (H700, muOS): su dueño informa de una emulación mucho mejor y sin input lag. Aún sin cifras; sin probar en una R36S ni en enlace entre consolas.**

## English

- **RetroArch no longer closes when a game starts.** RetroArch (its SDL) replaced the handler the N64 emulator needs; it is put back. Seen and fixed with a console's own RetroArch in an emulator, with the OpenGL core; the Vulkan core shares the code.
- **Controls are not delayed without need.** *Even Out Slow Frames* took the wait for the sound for slow work, and could run 2 or 3 frames ahead for nothing.
- The link core no longer reads past the end of a picture whose black left edge is cut.
- **A log for reports:** *PixelTether: Write Logs* (off by default) now also writes `PixelTether-n64-debug.txt` next to the game: each step of the start, errors of the GPU, and where it crashed.
- The emulation is the same: it links with 1.6.0 and 1.6.1. Install it with *Cores > Install and update cores*. No governor is touched.

## Español

- **RetroArch ya no se cierra al empezar un juego.** RetroArch (su SDL) reemplazaba el gestor que necesita el emulador de N64; ahora se vuelve a poner. Visto y corregido con el RetroArch de una consola en un emulador, con el núcleo OpenGL; el de Vulkan comparte el código.
- **Los controles no se retrasan sin necesidad.** *Even Out Slow Frames* tomaba la espera del sonido por trabajo lento, y podía ir 2 o 3 fotogramas por delante para nada.
- El núcleo de enlace ya no lee más allá del final de una imagen a la que se le recorta el borde izquierdo negro.
- **Un registro para avisar de fallos:** *PixelTether: Write Logs* (apagado por defecto) ahora también escribe `PixelTether-n64-debug.txt` junto al juego: cada paso del arranque, errores de la GPU y dónde se cerró.
- La emulación es la misma: enlaza con 1.6.0 y 1.6.1. Se instala con *Cores > Instalar y actualizar cores*. No se toca ningún gobernador.
