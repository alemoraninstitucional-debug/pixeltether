**PixelTether Room 0.4.9 for Android: pre-release, AI-generated, built and tested on PC only. / PixelTether Room 0.4.9 para Android: pre-release, generada con IA, compilada y probada solo en PC.**

## English

- **Fix: "Open room" fell back to "Open room" the first time.** The previous room's "room closed" notice stayed
  queued and closed the new room right after it opened (room log: "room open" followed at once by "room closed").
  The queue now starts empty with every room, and a late Wi-Fi Direct answer after a room was closed is ignored.
- Everything from 0.4.8 (game port reopened by itself, gentler Wi-Fi Direct check). Bundles gpSP 2.3.5.

## Español

- **Arreglo: "Abrir sala" volvía a "Abrir sala" la primera vez.** El aviso "sala cerrada" de la sala anterior
  quedaba en cola y cerraba la sala nueva apenas se abría (registro: "room open" seguido al instante de "room
  closed"). Ahora cada sala empieza con la cola vacía y se ignora una respuesta tardía de Wi-Fi Direct de una sala ya
  cerrada.
- Todo lo de la 0.4.8 (el puerto de juego se reabre solo, chequeo de Wi-Fi Direct más prudente). Incluye gpSP 2.3.5.
