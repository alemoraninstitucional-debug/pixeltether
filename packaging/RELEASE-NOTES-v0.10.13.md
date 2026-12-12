**PixelTether v0.10.13: pre-release, AI-generated, tested on PC; the regulatory cause was found on an RG353V. / PixelTether v0.10.13: pre-release, generado con IA, probado en PC; la causa regulatoria se encontró en una RG353V.**

## English

- **No more freezes every 61 s with the improved Wi-Fi driver.** Field (RG353V, rtw88): the console joined the
  phone's room at 80 MHz under the kernel's world rules, then took the phone's country from its beacons (20 MHz only
  in that band), and 60 s later the kernel left the channel (its regulatory grace period): a 5-7 s freeze every
  minute. Now, before joining a room, the console sets the country the room itself advertises (what the kernel
  adopts anyway after joining), also when the home network left another country; it joins at a width that country
  allows and nothing changes later. The kernel's own rules come back when the link ends.
- **The improved driver always loads when you enter Wi-Fi:** also when Wi-Fi is opened right after the app starts,
  or left and entered again quickly (both made a game run on the original driver).
- **More drivers in the repository (download list read at each update check):** dArkOS on RK3326 (R36S, RG351,
  RGB10…, kernel 4.4.189): Realtek's USB drivers for RTL8821CU/8811CU ("AC600"), RTL8822BU/8812BU, RTL8812AU/8821AU
  and RTL8814AU, built with power saving and USB packet grouping off (less lag). dArkOS ships two different
  4.4.189 kernels for RK3326; the app tells them apart by the console model and a kernel symbol and only offers the
  matching build (older apps never offer these). Not tested on a console yet: the app says so before downloading.
- The download list never offers a driver for a device two drivers claim (the app never guesses).
- Diagnostics report: NetworkManager / wpa_supplicant messages (same clock as the kernel's).
- Bundles gpSP 2.3.13 and Gambatte 1.3.14 (version label only). Use it with PixelTether Room 0.4.19.

## Español

- **Se acabaron las congelaciones cada 61 s con el driver Wi-Fi mejorado.** En pruebas reales (RG353V, rtw88), la
  consola entraba a la sala del celular a 80 MHz con las reglas "mundiales" del kernel; luego tomaba el país del
  celular de sus balizas (que solo permite 20 MHz en esa banda), y 60 s después el kernel la sacaba del canal (su
  plazo de gracia regulatorio): una pausa de 5-7 s cada minuto. Ahora, antes de unirse a una sala, la consola fija el
  país que anuncia la propia sala (lo que el kernel adopta de todos modos después), también cuando la red de casa dejó
  otro país; entra con un ancho permitido y nada cambia después. Al terminar la conexión vuelven las reglas del kernel.
- **El driver mejorado siempre se carga al entrar a Wi-Fi:** también si abres Wi-Fi apenas inicia la app, o sales y
  vuelves a entrar enseguida (en ambos casos la partida corría con el driver original).
- **Más drivers en el repositorio (la lista se lee en cada búsqueda de actualizaciones):** dArkOS en RK3326 (R36S,
  RG351, RGB10…, kernel 4.4.189): drivers USB de Realtek para RTL8821CU/8811CU ("AC600"), RTL8822BU/8812BU,
  RTL8812AU/8821AU y RTL8814AU, compilados sin ahorro de energía ni agrupación de paquetes USB (menos atraso). dArkOS
  usa dos kernels 4.4.189 distintos en RK3326; la app los distingue por el modelo de consola y un símbolo del kernel,
  y solo ofrece el que corresponde (las versiones anteriores de la app nunca los ofrecen). Aún sin probar en consola:
  la app lo avisa antes de descargar.
- La lista nunca ofrece un driver para un dispositivo que reclaman dos drivers (la app nunca adivina).
- Informe de diagnóstico: mensajes de NetworkManager / wpa_supplicant (con el mismo reloj que los del kernel).
- Incluye gpSP 2.3.13 y Gambatte 1.3.14 (solo cambia la etiqueta de versión). Úsalo con PixelTether Room 0.4.19.
