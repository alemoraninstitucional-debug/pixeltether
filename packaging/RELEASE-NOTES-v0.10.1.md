**PixelTether v0.10.1: pre-release, AI-generated, tested on PC only. / PixelTether v0.10.1: pre-release, generado con IA, probado solo en PC.**

## English

- **muOS Wi-Fi no longer left dead after a room:** closing a room now starts muOS' own network service again
  (`S02network.sh start`, your saved networks), instead of failing. "Repair Wi-Fi" and "Search networks" also start
  it when it is stopped, so the Wi-Fi screen can manage networks on muOS again.
- **muOS 2606 launches PixelTether cores:** core entries use lowercase keys like every stock one (muOS launches
  `mu-<key>`); older entries are renamed on Install and update.
- **Lower input lag in RetroArch for PixelTether cores only:** a per-core override with `audio_latency = 64` and
  `video_threaded = false` is added for every retroarch.cfg found (dArkOS retroarch and retroarch32 included).
  Values you already set are kept; uninstall restores the files.
- **Start + Select keeps an established link** (exits like the Exit menu); an unfinished attempt is still closed.
- Bundles gpSP 2.3.1 and Gambatte 1.3.2.

Evidence: PC test suites. Not yet run on a physical console.

## Español

- **El Wi-Fi de muOS ya no queda muerto después de una sala:** al cerrar una sala se vuelve a iniciar el servicio de
  red de muOS (`S02network.sh start`, con tus redes guardadas) en lugar de fallar. "Reparar Wi-Fi" y "Buscar redes"
  también lo inician si está detenido, así que la pantalla de Wi-Fi vuelve a administrar redes en muOS.
- **muOS 2606 abre los núcleos de PixelTether:** las entradas usan claves en minúsculas como todas las de muOS (muOS
  lanza `mu-<clave>`); las entradas anteriores se renombran al Instalar y actualizar.
- **Menos retraso en RetroArch, solo para los núcleos de PixelTether:** se agrega un ajuste por núcleo con
  `audio_latency = 64` y `video_threaded = false` en cada retroarch.cfg encontrado (incluye retroarch y retroarch32
  de dArkOS). Se respetan los valores que ya tenías; al desinstalar se restauran los archivos.
- **Start + Select mantiene una conexión ya establecida** (sale como el menú Salir); un intento sin terminar se sigue cerrando.
- Incluye gpSP 2.3.1 y Gambatte 1.3.2.

Evidencia: pruebas en PC. Aún sin probar en una consola física.
