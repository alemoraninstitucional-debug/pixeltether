**PS1 OpenGL 1.6.3 for PixelTether: pre-release, AI-generated. A test build with the faster pictures ran better on a RG34XX-SP, by its owner's account (no figures yet); the rest is tested on PC and with a console's software in an emulator. / PS1 OpenGL 1.6.3 para PixelTether: pre-release, generado con IA. Una versión de prueba con las imágenes más rápidas fue mejor en una RG34XX-SP, según su dueño (aún sin cifras); el resto está probado en PC y con el software de una consola en un emulador.**

## English

- **Much less waiting for each picture.** On Mali, 1.6.1 left each picture in memory that is slow to read: on a RG34XX-SP with PS1 OpenGL the frontend took about 45 ms to collect one, and games ran at about 40 % speed there. Pictures now go to fast memory; if reading is slow all the same, the core changes to another way by itself. In both Pickles and RetroArch.
- **Controls are not delayed without need.** *Even Out Slow Frames* took the wait for the sound for slow work, and could run 2 or 3 frames ahead for nothing.
- **A log for reports:** *PixelTether: Write Logs* (off by default) now also writes `PixelTether-psxgl-debug.txt` next to the game: each step of the start, errors of the GPU, and where it crashed.
- The emulation is the same: it links with 1.6.0 and 1.6.1. Install it with *Cores > Install and update cores*. No governor is touched.

## Español

- **Mucha menos espera por cada imagen.** En Mali, la 1.6.1 dejaba cada imagen en una memoria lenta de leer: en una RG34XX-SP con PS1 OpenGL, el frontend tardaba unos 45 ms en recoger una, y ahí los juegos iban a un 40 % de velocidad. Ahora van a memoria rápida; si aun así la lectura es lenta, el núcleo cambia solo a otro método. En Pickles y en RetroArch.
- **Los controles no se retrasan sin necesidad.** *Even Out Slow Frames* tomaba la espera del sonido por trabajo lento, y podía ir 2 o 3 fotogramas por delante para nada.
- **Un registro para avisar de fallos:** *PixelTether: Write Logs* (apagado por defecto) ahora también escribe `PixelTether-psxgl-debug.txt` junto al juego: cada paso del arranque, errores de la GPU y dónde se cerró.
- La emulación es la misma: enlaza con 1.6.0 y 1.6.1. Se instala con *Cores > Instalar y actualizar cores*. No se toca ningún gobernador.
