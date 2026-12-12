**PixelTether Room 0.4.8 for Android: pre-release, AI-generated, built and tested on PC only. / PixelTether Room 0.4.8 para Android: pre-release, generada con IA, compilada y probada solo en PC.**

## English

- **Fix: "cannot reach the phone (Connection refused)".** Consoles still paired with the phone but could not
  join its game room. When the phone's Wi-Fi Direct group resets its address (the phone drops or re-creates the
  group), Android closes the room's game port, and 0.4.7 never opened it again. The room now checks its game port
  every second and reopens it by itself; the room log notes "game port ... reopening" / "open again". If a console
  saw the message, press R2 again.
- The Wi-Fi Direct health check added in 0.4.7 is gentler: it re-creates the group only after three missed checks
  and only if Android also says the group is not formed (some phones answer "no group info" while it is fine,
  and re-creating it then reset its address).
- Bundles gpSP 2.3.5, like 0.4.7. No console update is needed.

## Español

- **Arreglo: "cannot reach the phone (Connection refused)".** Las consolas se emparejaban con el celular pero no
  podían entrar a su sala de juego. Cuando el grupo Wi-Fi Direct del celular reinicia su dirección (el celular lo
  suelta o lo vuelve a crear), Android cierra el puerto de juego de la sala, y la 0.4.7 no lo volvía a abrir.
  Ahora la sala revisa su puerto cada segundo y lo reabre sola; el registro de la sala anota "game port ...
  reopening" / "open again". Si una consola mostró el mensaje, pulsa R2 de nuevo.
- El chequeo de Wi-Fi Direct de la 0.4.7 es más prudente: solo vuelve a crear el grupo tras tres revisiones fallidas
  y solo si Android también dice que el grupo no está formado (algunos celulares responden "sin información" aunque
  el grupo esté bien, y recrearlo reiniciaba su dirección).
- Incluye gpSP 2.3.5, igual que la 0.4.7. No hace falta actualizar la consola.
