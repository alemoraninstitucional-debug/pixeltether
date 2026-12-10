**gpSP 2.0.0 for PixelTether 0.9.x: pre-release, AI-generated, not run on a physical console yet. / gpSP 2.0.0 para PixelTether 0.9.x: pre-release, generado con IA, aún sin probar en una consola física.**

## English

New: **phone rooms** (PixelTether 0.9.0 + the Android app *PixelTether Room* android-v0.1.0). When the console is
linked to a phone room, **R2** sends this console's game and save state to the phone and plays as one of 2 to 4 GBAs
the phone links together; R2 again ends it and the console keeps its own game. Console-to-console links are unchanged.
Needs PixelTether 0.9.0 or newer (the core updater only offers it there).

Evidence: PC (x86_64) only, with the real gpSP core in phone-room mode against the real link server on 127.0.0.1 (2 and 4 consoles, hashes every 60 frames, corruption -> resync, untrusted core refused), and a recorded 2/4-player run replayed bit-exact by the arm64 core under QEMU. **Nothing in this release has run on a phone or a physical console yet**: Wi-Fi Direct, speed on real phones and consoles, and battery are unknown.

## Español

Nuevo: **salas del celular** (PixelTether 0.9.0 + la app de Android *PixelTether Room* android-v0.1.0). Cuando la
consola está enlazada a una sala del celular, **R2** envía el juego y el estado de esta consola al celular y juega como
una de las 2 a 4 GBA que el celular enlaza entre sí; R2 otra vez lo termina y la consola sigue con su propio juego. Los
enlaces entre consolas no cambian. Necesita PixelTether 0.9.0 o más nuevo.

Evidencia: solo PC (x86_64), con el core gpSP real en modo sala del celular contra el servidor de enlace real en 127.0.0.1 (2 y 4 consolas, huellas cada 60 cuadros, corrupción -> resincronización, core no confiable rechazado), y una partida grabada de 2/4 jugadores reproducida idéntica por el core arm64 bajo QEMU. **Nada de esta versión ha corrido todavía en un celular ni en una consola física**: Wi-Fi Direct, velocidad real y batería son desconocidos.
