**PixelTether v0.10.14: pre-release, AI-generated, tested on PC; based on RG353V field logs. / PixelTether v0.10.14: pre-release, generado con IA, probado en PC; basado en registros de una RG353V.**

## English

- **No more 5-7 s freezes with the improved Wi-Fi driver:** while it is loaded, the kernel's Wi-Fi waits longer
  before giving up on the phone when a few beacons are missed (the phone's short off-channel gaps); this did by
  itself what the test script did. The kernel's values come back when the driver is released.
- **Closing the room on the phone ends the link on the console by itself** (about 20 s without an answer from the
  phone), and the Wi-Fi is restored: no more *Settings > Disconnect* first.
- **A room refused with "a password is required"** (same room name opened again) gets a fresh scan and one more try.
- **Home network back after a link** even when NetworkManager was restarting at that moment (waits up to 20 s).
- Wi-Fi > Advanced shows the firmware and processor by name.
- Use it with PixelTether Room 0.4.20. The gpSP and Gambatte cores did not change (2.3.13 / 1.3.14).

## Español

- **Se acabaron las pausas de 5-7 s con el driver Wi-Fi mejorado:** mientras está cargado, el Wi-Fi del kernel
  espera más antes de dar por perdido al celular cuando faltan algunas balizas (los huecos cortos en que el celular
  sale de su canal); hace solo lo que hacía el script de prueba. Al soltar el driver vuelven los valores del kernel.
- **Cerrar la sala en el celular termina el enlace en la consola sola** (unos 20 s sin respuesta del celular) y
  restaura el Wi-Fi: ya no hace falta *Configuración > Desconectar*.
- **Una sala que responde "se requiere contraseña"** (el mismo nombre abierto otra vez) recibe un escaneo nuevo y un
  intento más.
- **Vuelve la red de casa después de un enlace** aunque NetworkManager se estuviera reiniciando en ese momento (espera
  hasta 20 s).
- Wi-Fi > Avanzado muestra el sistema y el procesador por su nombre.
- Úsalo con PixelTether Room 0.4.20. Los núcleos gpSP y Gambatte no cambiaron (2.3.13 / 1.3.14).
