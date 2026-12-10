**PixelTether v0.9.0: pre-release, AI-generated, first test of phone rooms. / Pre-release, generado con IA, primera prueba de las salas del celular.**

## English

v0.9.0 adds **phone rooms**: an Android phone with *PixelTether Room* becomes the link server and 2 to 4 consoles play
GBA link games together (e.g. 4-player Multi-Play). Update from the app (*Settings & status > Check for update*).
Earlier versions stay available.

Evidence: PC (x86_64) only, with the real gpSP core in phone-room mode against the real link server on 127.0.0.1 (2 and 4 consoles, hashes every 60 frames, corruption -> resync, untrusted core refused), and a recorded 2/4-player run replayed bit-exact by the arm64 core under QEMU. **Nothing in this release has run on a phone or a physical console yet**: Wi-Fi Direct, speed on real phones and consoles, and battery are unknown.

### How to play (GBA, 2 to 4 consoles)
1. **Phone (Android 10 or newer):** install *PixelTether Room* (`PixelTether-Room-android-v0.1.0.apk`), open it,
   write a room name and tap **Open room**. Your phone keeps its normal Wi-Fi if it can (most phones can).
2. **Each console (PixelTether 0.9.0):** *Wi-Fi rooms > Search rooms*: the phone shows as **Android server**. Join it
   (the console takes a fixed address 192.168.49.100-249, with no gateway and no DNS: its internet and the emulators
   are not touched). Accept the console on the phone.
3. Open the GBA game with the **gpSP PixelTether core 2.0.0** on every console and press **R2**. Each console sends its
   own game and save state to the phone (shown in % on screen) and waits.
4. When everybody is in, tap **Start** on the phone. The phone runs every GBA with the link cable between them; each
   console keeps drawing its own game and only sends its buttons (about 2 frames of input delay).
5. **R2** again ends it on that console, which keeps playing its own game from there. The phone never sends a game to
   a console.

### Downloads

| File | What it is for |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Includes gpSP 2.0.0 and Gambatte. |
| `PixelTether-v0.9.0.muxapp` | muOS app. Includes gpSP 2.0.0 and Gambatte. |
| `PixelTether-v0.9.0-gpSP-core.zip` | gpSP link core 2.0.0 alone (aarch64 + armhf) |
| `PixelTether-v0.9.0-Gambatte-core.zip` | Gambatte link core alone (aarch64 + armhf) |
| `PixelTether-v0.9.0-Source.zip` | source code snapshot (includes the Android app and the link server) |

The phone app is its own release: **android-v0.1.0**.

### Also
- Console-to-console links are unchanged (Wi-Fi rooms, USB, LAN); R2 link button, L2 fast forward.
- Only gpSP (GBA) has phone rooms for now. GB/GBC, NES, SNES and Neo Geo keep their console-to-console links.

## Español

v0.9.0 agrega las **salas del celular**: un celular Android con *PixelTether Room* hace de servidor de enlace y de 2 a 4
consolas juegan juntas juegos de GBA con cable link (por ejemplo Multi-Play de 4 jugadores). Actualiza desde la app
(*Configuración y estado > Buscar actualización*). Las versiones anteriores siguen disponibles.

Evidencia: solo PC (x86_64), con el core gpSP real en modo sala del celular contra el servidor de enlace real en 127.0.0.1 (2 y 4 consolas, huellas cada 60 cuadros, corrupción -> resincronización, core no confiable rechazado), y una partida grabada de 2/4 jugadores reproducida idéntica por el core arm64 bajo QEMU. **Nada de esta versión ha corrido todavía en un celular ni en una consola física**: Wi-Fi Direct, velocidad real y batería son desconocidos.

### Cómo jugar (GBA, de 2 a 4 consolas)
1. **Celular (Android 10 o más nuevo):** instala *PixelTether Room* (`PixelTether-Room-android-v0.1.0.apk`), ábrela,
   escribe un nombre de sala y toca **Open room**. El celular mantiene su Wi-Fi normal si puede (casi todos pueden).
2. **Cada consola (PixelTether 0.9.0):** *Salas Wi-Fi > Buscar salas*: el celular aparece como **Servidor Android**.
   Únete (la consola toma una dirección fija 192.168.49.100-249, sin puerta de enlace ni DNS: su internet y los
   emuladores no se tocan). Acepta la consola en el celular.
3. Abre el juego de GBA con el **core gpSP PixelTether 2.0.0** en cada consola y pulsa **R2**. Cada consola envía su
   propio juego y su estado al celular (se ve el % en pantalla) y espera.
4. Cuando estén todas, toca **Start** en el celular. El celular corre todas las GBA con el cable link entre ellas; cada
   consola sigue dibujando su propio juego y solo envía sus botones (unos 2 cuadros de retraso de entrada).
5. **R2** otra vez lo termina en esa consola, que sigue jugando su propio juego desde ahí. El celular nunca envía un
   juego a una consola.

### También
- Los enlaces entre consolas no cambian (salas Wi-Fi, USB, LAN); R2 para el enlace, L2 avance rápido.
- Por ahora solo gpSP (GBA) tiene salas del celular. GB/GBC, NES, SNES y Neo Geo siguen con su enlace entre consolas.
- La app del celular es su propia versión: **android-v0.1.0**.
