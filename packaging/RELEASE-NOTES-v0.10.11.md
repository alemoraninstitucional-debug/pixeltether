**PixelTether v0.10.11: pre-release, AI-generated, tested on PC only. / PixelTether v0.10.11: pre-release, generado con IA, probado solo en PC.**

## English

- **Wi-Fi power saving off on every interface of the radio during a link.** Field: the RG353V (rtl8821cs) had a
  second interface of the same chip, `p2p0`, with power saving on next to `wlan0` off, and measured 79 ms round
  trips with 75 ms jitter where an RG34XXSP with the same chip measured 16 ms. Realtek drivers usually keep one power
  state per chip; with three players the slowest console sets everyone's pace. Restored when the link ends.
- **Diagnostics report:** reads the Wi-Fi driver's power and aggregation parameters also when the driver is built
  into the kernel (rtl8821cs → `/sys/module/8821cs`).
- Bundles gpSP 2.3.11 and Gambatte 1.3.12 (version label only). Use it with PixelTether Room 0.4.16.

## Español

- **Ahorro de energía del Wi-Fi apagado en todas las interfaces del chip durante el enlace.** En pruebas reales, la
  RG353V (rtl8821cs) tenía una segunda interfaz del mismo chip, `p2p0`, con el ahorro encendido junto a `wlan0`
  apagado, y midió 79 ms de ida y vuelta con 75 ms de variación, cuando una RG34XXSP con el mismo chip midió 16 ms.
  Los drivers Realtek suelen tener un solo estado de energía por chip; con tres jugadores, la consola más lenta marca
  el ritmo de todos. Se restaura al terminar el enlace.
- **Informe de diagnóstico:** lee los parámetros de energía y agrupación del driver Wi-Fi también cuando el driver
  viene integrado en el kernel (rtl8821cs → `/sys/module/8821cs`).
- Incluye gpSP 2.3.11 y Gambatte 1.3.12 (solo cambia la etiqueta de versión). Úsalo con PixelTether Room 0.4.16.
