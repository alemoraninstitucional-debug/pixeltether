**PixelTether Room 0.1.0 (Android): pre-release, AI-generated, never run on a phone yet. / Pre-release, generado con IA, aún sin probar en un celular.**

## English

The phone app of PixelTether: it opens a Wi-Fi Direct room ("DIRECT-PT-<name>") that PixelTether 0.9.0 consoles join,
and runs the GBA link server for 2 to 4 consoles. Android 10 or newer, arm64.

- **Install:** download the APK on the phone and open it; Android asks once to allow installs from your browser or
  file manager. The APK is signed with the PixelTether release key: later versions install over it.
- **Updates:** the app checks this repository's `android-v*` releases (at most every 6 h, or *Check for update*),
  verifies the SHA-256 below and the signing key, then Android asks you to confirm.
- It only runs official gpSP builds (trusted list inside the APK); it never sends a game to a console.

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

## Español

La app de celular de PixelTether: abre una sala Wi-Fi Direct ("DIRECT-PT-<nombre>") a la que se unen las consolas con
PixelTether 0.9.0, y corre el servidor de enlace de GBA para 2 a 4 consolas. Android 10 o más nuevo, arm64.

- **Instalar:** descarga la APK en el celular y ábrela; Android pide una vez permitir instalaciones desde tu navegador o
  gestor de archivos. La APK está firmada con la llave de PixelTether: las versiones siguientes se instalan encima.
- **Actualizaciones:** la app revisa las versiones `android-v*` de este repositorio (como mucho cada 6 h, o *Check for
  update*), verifica el SHA-256 de abajo y la llave de firma, y Android te pide confirmar.
- Solo corre builds oficiales de gpSP (lista de confianza dentro de la APK); nunca envía un juego a una consola.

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
