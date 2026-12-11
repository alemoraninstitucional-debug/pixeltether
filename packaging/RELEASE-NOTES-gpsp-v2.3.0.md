**gpSP 2.3.0 for PixelTether 0.10.x: pre-release, AI-generated, not run on a physical console yet. / gpSP 2.3.0 para PixelTether 0.10.x: pre-release, generado con IA, aún sin probar en una consola física.**

## English

- **Smoother phone rooms:** the shared input delay is picked from the real network (1 to 4 frames) and now adapts
  during the game for every player at once when the Wi-Fi gets better or worse.
- **Four Swords / Multi-Play fixes:** a slower console no longer piles up lag; serial-mode fix in the link registers;
  the link busy bit survives a resync; same default sound rate as the phone (fewer resyncs).
- **Security:** phone-room connections use a fresh key per connection (PTH2); names with accents are accepted.

Evidence: PC (x86_64; arm64 under QEMU for the console link test), room and security suites with the real core.

## Español

- **Salas del celular más fluidas:** el retraso de entrada compartido se elige según la red real (1 a 4 cuadros) y ahora
  se ajusta durante el juego, para todos a la vez, si el Wi-Fi mejora o empeora.
- **Arreglos de Four Swords / Multi-Play:** una consola más lenta ya no acumula retraso; arreglo del modo serial en los
  registros de enlace; el bit de ocupado se conserva tras una resincronización; misma frecuencia de sonido que el
  celular (menos resincronizaciones).
- **Seguridad:** las conexiones con el celular usan una clave nueva por conexión (PTH2); se aceptan nombres con acentos.

Evidencia: PC (x86_64; arm64 bajo QEMU para la prueba de enlace), pruebas de salas y de seguridad con el núcleo real.
