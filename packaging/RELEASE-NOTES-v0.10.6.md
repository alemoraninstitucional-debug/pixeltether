**PixelTether v0.10.6: pre-release, AI-generated, tested on PC only. / PixelTether v0.10.6: pre-release, generado con IA, probado solo en PC.**

## English

- **The console goes back to the phone's room by itself.** Field (RG34XXSP, muOS 2606): about a minute after
  joining a phone room, every game, the console fell off the phone's Wi-Fi and only came back when the PixelTether
  app was opened again. On consoles that join through the system's Wi-Fi supplicant (muOS), PixelTether now checks
  every 2 seconds that the console is still on the room; if not, it writes in `backend.log` what the Wi-Fi said
  (disconnected, or switched to another network such as the home Wi-Fi), chooses the room again and puts the room
  address back. The log lines start with "wifi watch:"; please send them if the console still drops.
- Bundles gpSP 2.3.6 and Gambatte 1.3.7 (version label only).

## Español

- **La consola vuelve sola a la sala del celular.** En pruebas reales (RG34XXSP, muOS 2606), cerca de un minuto
  después de unirse a una sala de celular, en cada partida, la consola se salía del Wi-Fi del celular y solo volvía
  al abrir de nuevo la app PixelTether. En las consolas que se unen mediante el Wi-Fi del sistema (muOS),
  PixelTether ahora revisa cada 2 segundos que la consola siga en la sala; si no, anota en `backend.log` qué dijo el
  Wi-Fi (desconectado, o cambiado a otra red como el Wi-Fi de casa), vuelve a elegir la sala y repone la dirección
  de la sala. Las líneas empiezan con "wifi watch:"; mándalas si la consola se sigue cayendo.
- Incluye gpSP 2.3.6 y Gambatte 1.3.7 (solo cambia la etiqueta de versión).
