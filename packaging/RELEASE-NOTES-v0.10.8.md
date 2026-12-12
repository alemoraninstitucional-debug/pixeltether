**PixelTether v0.10.8: pre-release, AI-generated, tested on PC only. / PixelTether v0.10.8: pre-release, generado con IA, probado solo en PC.**

## English

- **Smoother phone rooms (gpSP 2.3.8).** Inputs and link data also go over UDP, each packet repeating the last
  frames, so a lost Wi-Fi packet no longer freezes the game (TCP stays as the backup; older phones work as before).
  The console's connection to the phone room marks game packets as
  voice/game traffic for the Wi-Fi (DSCP EF / WMM voice queue) and resends a lost packet after one timeout
  instead of backing off (thin-stream TCP). Use it with PixelTether Room 0.4.12, which also picks the delay from
  the network and keeps every console's place after a pause (3-4 players).
- Tip: Status → Wi-Fi mode **Turbo** turns the console's Wi-Fi power saving off during a link. On the RG34XXSP
  the room measured 33 ms round trips with power saving on; Turbo usually lowers that (more battery use).
- Bundles gpSP 2.3.8 and Gambatte 1.3.9 (version label only).

## Español

- **Salas del celular más fluidas (gpSP 2.3.8).** Las entradas y los datos del cable también van por UDP, y cada
  paquete repite los últimos frames: un paquete perdido en el Wi-Fi ya no congela el juego (TCP queda de respaldo;
  los celulares con versiones anteriores funcionan como antes). La conexión de la consola con la sala del celular marca los
  paquetes del juego como tráfico de voz/juego para el Wi-Fi (DSCP EF / cola de voz WMM) y reenvía un paquete
  perdido tras una sola espera, en vez de esperar cada vez más (TCP de flujo ligero). Úsalo con PixelTether Room
  0.4.12, que además elige el retraso según la red y conserva el lugar de cada consola tras una pausa (3-4
  jugadores).
- Consejo: Estado → modo Wi-Fi **Turbo** apaga el ahorro de energía del Wi-Fi de la consola durante el enlace. En
  la RG34XXSP la sala midió 33 ms de ida y vuelta con el ahorro encendido; Turbo suele bajarlo (gasta más batería).
- Incluye gpSP 2.3.8 y Gambatte 1.3.9 (Gambatte: solo cambia la etiqueta de versión).
