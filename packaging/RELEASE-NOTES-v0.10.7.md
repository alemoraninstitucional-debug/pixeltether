**PixelTether v0.10.7: pre-release, AI-generated, tested on PC only. / PixelTether v0.10.7: pre-release, generado con IA, probado solo en PC.**

## English

- **muOS no longer pulls the console out of a phone room after a minute.** Field (RG34XXSP, muOS 2606): the 0.10.6
  log showed muOS restarting its Wi-Fi supplicant 64 s after the console joined the room. muOS runs a network
  keepalive (`keepalive.sh`) that checks its own connection every 20 s and, after three failed checks, reconnects
  the saved network. While PixelTether's Wi-Fi link is up, that keepalive is now paused (SIGSTOP: not killed, no
  muOS file changed) and it is resumed when the link ends, also after a crash. `backend.log` notes "muOS network
  keepalive (pid N) paused while linked".
- The "wifi watch" from 0.10.6 stays as a second safety net.
- Bundles gpSP 2.3.7 and Gambatte 1.3.8 (version label only).

## Español

- **muOS ya no saca a la consola de la sala del celular al minuto.** En pruebas reales (RG34XXSP, muOS 2606), el
  registro de la 0.10.6 mostró a muOS reiniciando su Wi-Fi 64 s después de que la consola entró a la sala. muOS
  tiene un vigilante de red (`keepalive.sh`) que revisa su propia conexión cada 20 s y, tras tres revisiones
  fallidas, reconecta la red guardada. Mientras el enlace Wi-Fi de PixelTether está activo, ese vigilante queda en
  pausa (SIGSTOP: no se mata ni se cambia ningún archivo de muOS) y se reanuda al terminar el enlace, también si algo
  falla. `backend.log` anota "muOS network keepalive (pid N) paused while linked".
- El "wifi watch" de la 0.10.6 sigue como segunda red de seguridad.
- Incluye gpSP 2.3.7 y Gambatte 1.3.8 (solo cambia la etiqueta de versión).
