**PixelTether v0.10.12: pre-release, AI-generated, tested on PC; the RG353V driver was tested once by hand on the console. / PixelTether v0.10.12: pre-release, generado con IA, probado en PC; el driver de la RG353V se probó una vez a mano en la consola.**

## English

- **Better Wi-Fi drivers, downloaded by the app when your console needs one.** The app recognises the firmware,
  the processor, the exact kernel build and the Wi-Fi chip (built-in or USB) and picks the matching package by
  itself; you only answer yes once to download it. It is used **only while you are in Wi-Fi** (and during a game
  started from there): entering Wi-Fi loads it in memory, leaving Wi-Fi or ending the link puts the console's own
  driver back, and a reboot always does. Nothing is installed in the system; the download is kept in the app's
  folder. Every file is checked against its SHA-256 before use; any failure puts the original driver back.
- **Why:** on the RG353V (dArkOS, RTL8821CS) the system's Realtek driver delivered the phone room's data 40-90 ms
  late in bursts. With rtw88, Linux's own driver for that chip, built for dArkOS' kernel: screen refreshes lost
  269-307 → 23-26 per 600 frames, median lateness 39-54 → 7-17 ms (same game, same phone).
- **Available now:** dArkOS on RK3566 (kernel 5.10.226): RTL8821CS (tested), and RTL8723BS/CS/DS, RTL8822BS/CS
  built-in chips plus USB adapters RTL8821CU/8811CU ("AC600"), RTL8822BU/CU, RTL8812AU, RTL8821AU, RTL8814AU and
  RTL8723DU (built, not tested yet: the app says so before downloading). More consoles (RK3326 / ArkOS) will be
  added to the repository's `drivers/` folder; the app reads the newest list at each update check, without a new
  version.
- Wi-Fi > Advanced shows what was detected, and lets you download, delete or switch off the improved driver.
- Driver sources, licence (GPL-2.0 OR BSD-3-Clause) and build recipe: `src/drivers/`; firmware from linux-firmware.
- Bundles gpSP 2.3.12 and Gambatte 1.3.13 (version label only). Use it with PixelTether Room 0.4.18.

## Español

- **Mejores drivers Wi-Fi, que la app descarga cuando tu consola lo necesita.** La app reconoce el sistema, el
  procesador, la compilación exacta del kernel y el chip Wi-Fi (interno o USB), y elige sola el paquete que
  corresponde; tú solo respondes que sí una vez para descargarlo. Se usa **solo mientras estás en Wi-Fi** (y en la
  partida iniciada desde ahí): al entrar a Wi-Fi se carga en memoria, y al salir de Wi-Fi o terminar la conexión
  vuelve el driver propio de la consola; reiniciar siempre lo devuelve. No se instala nada en el sistema; la
  descarga queda en la carpeta de la app. Cada archivo se comprueba con su SHA-256 antes de usarlo; ante cualquier
  fallo vuelve el driver original.
- **Por qué:** en la RG353V (dArkOS, RTL8821CS), el driver Realtek del sistema entregaba los datos de la sala del
  celular con 40-90 ms de atraso en ráfagas. Con rtw88, el driver de Linux para ese chip compilado para el kernel
  de dArkOS: refrescos perdidos 269-307 → 23-26 cada 600 frames; atraso típico 39-54 → 7-17 ms (mismo juego y
  celular).
- **Disponibles ahora:** dArkOS en RK3566 (kernel 5.10.226): RTL8821CS (probado), y los chips internos
  RTL8723BS/CS/DS y RTL8822BS/CS más los adaptadores USB RTL8821CU/8811CU ("AC600"), RTL8822BU/CU, RTL8812AU,
  RTL8821AU, RTL8814AU y RTL8723DU (compilados, aún sin probar: la app lo avisa antes de descargar). Se irán
  sumando más consolas (RK3326 / ArkOS) a la carpeta `drivers/` del repositorio; la app lee la lista más nueva en
  cada búsqueda de actualizaciones, sin necesidad de una versión nueva.
- Wi-Fi > Avanzado muestra lo detectado y permite descargar, borrar o desactivar el driver mejorado.
- Código, licencia (GPL-2.0 OR BSD-3-Clause) y receta de compilación de los drivers: `src/drivers/`; firmware de
  linux-firmware.
- Incluye gpSP 2.3.12 y Gambatte 1.3.13 (solo cambia la etiqueta de versión). Úsalo con PixelTether Room 0.4.18.
