**PixelTether Room 0.4.17 for Android: pre-release, AI-generated, built and tested on PC only. / PixelTether Room 0.4.17 para Android: pre-release, generada con IA, compilada y probada solo en PC.**

## English

- **The shared delay can now go up to 6 frames (100 ms)** when a console's Wi-Fi needs it (it was 4). Field: an
  RG353V (rtl8821cs over SDIO) got its data up to 80-90 ms late in bursts whatever its power settings, lost half of
  its screen refreshes and slowed the whole room to ~42 fps. PC model: irregular 30 ± 25 ms network 57 → 60 fps;
  bursts like the RG353V's 32 → 46 fps. It only rises when the measured network needs it; the controls respond up to
  33 ms later in that case. Every console core since gpSP 2.0.0 accepts it; no console update needed.
- Same gpSP 2.3.11 as 0.4.16 (byte for byte).

## Español

- **El retraso compartido ahora puede subir hasta 6 frames (100 ms)** cuando el Wi-Fi de una consola lo necesita
  (antes 4). En pruebas reales, una RG353V (rtl8821cs por SDIO) recibía sus datos hasta 80-90 ms tarde en ráfagas,
  sin importar su ahorro de energía, perdía la mitad de sus refrescos y frenaba toda la sala a ~42 fps. Modelo en PC:
  red irregular de 30 ± 25 ms 57 → 60 fps; ráfagas como las de la RG353V 32 → 46 fps. Solo sube cuando la red medida
  lo necesita; en ese caso los controles responden hasta 33 ms más tarde. Todos los núcleos de consola desde gpSP
  2.0.0 lo aceptan; no hace falta actualizar las consolas.
- El mismo gpSP 2.3.11 que la 0.4.16 (byte por byte).
