**PixelTether v0.10.9: pre-release, AI-generated, tested on PC only. / PixelTether v0.10.9: pre-release, generado con IA, probado solo en PC.**

## English

- **Wi-Fi power saving is off during every Wi-Fi link, in every mode** (Normal, Optimized, Turbo), and comes back
  when the link ends (also after a crash). Field: RG353V and RG34XXSP (rtl8821cs) in a phone room with power saving
  on lost about half of their screen refreshes waiting for data that came in ~100 ms bursts (the game felt slow,
  ~41 fps instead of 60). Turbo now only adds the faster keepalive. Honest note: a later test in Turbo (power
  saving reported off) was still slow, so this is not the whole cause; the next two items measure it.
- **NetworkManager consoles (dArkOS and similar):** the temporary connection to a room asks NetworkManager to keep
  power saving off, so it cannot switch it back on mid-game.
- **gpSP 2.3.9:** when a frame's data is a few ms late, the console waits for it (up to 8 ms) instead of giving up
  the whole screen refresh. PC model with a very irregular Wi-Fi: 52 → 57 fps at delay 2, 60 fps at delay 3. The
  console log now also counts `waited=` (refreshes saved this way).
- **Timing measurement in `core-gpsp.log`:** every 600 frames a line "phone room timing" says how late the late
  data was (p50 / p95 / max ms), whether more frames arrived together with it (bursts) and how many frames were
  waiting ahead. This tells a Wi-Fi driver delivering in clumps from a delay shorter than the round trip.
- **Diagnostics report:** reads (never changes) the Wi-Fi driver's own power-saving and packet-aggregation
  parameters (Realtek drivers such as rtl8821cs keep a private power management that `iw` may not reach).
- Bundles gpSP 2.3.9 and Gambatte 1.3.10 (version label only).

## Español

- **El ahorro de energía del Wi-Fi se apaga durante todo enlace Wi-Fi, en cualquier modo** (Normal, Optimizado,
  Turbo), y vuelve al terminar el enlace (también si algo falla). En pruebas reales, la RG353V y la RG34XXSP
  (rtl8821cs) en una sala de celular con el ahorro encendido perdían cerca de la mitad de sus refrescos de pantalla
  esperando datos que llegaban en ráfagas de ~100 ms (el juego se sentía lento, ~41 fps en vez de 60). Turbo ahora
  solo agrega el mantenimiento más rápido de la conexión. Aclaración: una prueba posterior en Turbo (ahorro reportado
  como apagado) siguió lenta, así que no es toda la causa; los dos puntos siguientes lo miden.
- **Consolas con NetworkManager (dArkOS y similares):** la conexión temporal a una sala le pide a NetworkManager que
  mantenga el ahorro apagado, para que no lo vuelva a encender a mitad de partida.
- **gpSP 2.3.9:** cuando los datos de un frame llegan con unos ms de atraso, la consola los espera (hasta 8 ms) en
  vez de perder el refresco de pantalla entero. Modelo en PC con un Wi-Fi muy irregular: 52 → 57 fps con retraso 2,
  60 fps con retraso 3. El registro de la consola ahora cuenta también `waited=` (refrescos salvados así).
- **Medición de tiempos en `core-gpsp.log`:** cada 600 frames una línea "phone room timing" dice cuánto llegaron
  tarde los datos atrasados (p50 / p95 / máximo en ms), si llegaron más frames juntos (ráfagas) y cuántos frames
  esperaban adelantados. Así se distingue un driver Wi-Fi que entrega en grupos de un retraso menor que la ida y
  vuelta.
- **Informe de diagnóstico:** lee (nunca cambia) los parámetros propios de ahorro de energía y agrupación de
  paquetes del driver Wi-Fi (los drivers Realtek como rtl8821cs tienen un ahorro propio que `iw` puede no alcanzar).
- Incluye gpSP 2.3.9 y Gambatte 1.3.10 (Gambatte: solo cambia la etiqueta de versión).
