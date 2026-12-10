**PixelTether v0.8.5: pre-release, AI-generated, being tested on real consoles. / Pre-release, generado con IA, en pruebas en consolas reales.**

## English

v0.8.5 makes the NES / SNES / Neo Geo link cores selectable on ArkOS and dArkOS. Update from the app (*Settings &
status > Check for update*). Older versions stay available.

Evidence: from the diagnostics of an RG353V (dArkOS) and the real dArkOS `es_systems.cfg`. Checked on a PC with the
app's test suite on a simulated dArkOS tree. **Not yet run on a physical console.**

### Downloads

| File | What it is for |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Already includes the gpSP and Gambatte cores. |
| `PixelTether-v0.8.5.muxapp` | muOS app. Already includes the gpSP and Gambatte cores. |
| `PixelTether-v0.8.5-gpSP-core.zip` | gpSP link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.5-Gambatte-core.zip` | Gambatte link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.5-Source.zip` | source code snapshot |

### Fixed
- **The SNES / NES / Neo Geo link cores never showed up in EmulationStation on ArkOS / dArkOS.** The app copied the
  core into RetroArch's cores folder but did not add it to EmulationStation's core list, so it could not be picked
  (gpSP and Gambatte worked because they replace the stock core file). Now installing a core adds it as the **last**
  entry of the system's RetroArch core list (your default core does not change); uninstalling removes only that
  line. Restart EmulationStation, then pick *snes_pixeltether* (or nes / neogeo) in the game's or system's core option.
- **dArkOS has two systems named "snes"** (SuFami Turbo first, then the real SNES at `/roms/snes`): the app now picks
  the one whose folder matches, also for *Set as default*.
- If a firmware update rewrites `es_systems.cfg`, the core check reports it and *Repair* adds the entry again.

### Also in this version
- The bundled gpSP and Gambatte cores use the **R2** link button and **L2** fast forward (gpSP 1.2.0 / Gambatte 1.2.0).
  The NES / SNES / Neo Geo link cores 1.1.0 come from the core updater.

## Español

v0.8.5 hace que los cores de enlace de NES / SNES / Neo Geo se puedan elegir en ArkOS y dArkOS. Actualiza desde la app
(*Configuración y estado > Buscar actualización*). Las versiones anteriores siguen disponibles.

Evidencia: el diagnóstico de una RG353V (dArkOS) y el `es_systems.cfg` real de dArkOS. Probado en PC con la suite de la
app sobre un árbol simulado de dArkOS. **Aún sin probar en una consola física.**

### Corregido
- **Los cores de enlace de SNES / NES / Neo Geo nunca aparecían en EmulationStation en ArkOS / dArkOS.** La app copiaba
  el core a la carpeta de cores de RetroArch pero no lo agregaba a la lista de cores de EmulationStation, así que no se
  podía elegir (gpSP y Gambatte funcionaban porque reemplazan el archivo del core original). Ahora instalar un core lo
  agrega como **última** opción de la lista de cores de RetroArch del sistema (tu core por defecto no cambia);
  desinstalar quita solo esa línea. Reinicia EmulationStation y elige *snes_pixeltether* (o nes / neogeo) en la opción
  de core del juego o del sistema.
- **dArkOS tiene dos sistemas llamados "snes"** (primero SuFami Turbo, luego el SNES real en `/roms/snes`): la app ahora
  elige el que coincide con la carpeta, también en *Usar por defecto*.
- Si una actualización del firmware reescribe `es_systems.cfg`, la revisión de cores lo detecta y *Reparar* vuelve a
  agregar la entrada.

### También en esta versión
- Los cores gpSP y Gambatte incluidos usan **R2** para el enlace y **L2** para el avance rápido (gpSP 1.2.0 / Gambatte
  1.2.0). Los cores de enlace de NES / SNES / Neo Geo 1.1.0 llegan por el actualizador de cores.
