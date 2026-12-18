**Mupen64Plus-Next link core 1.4.1 for PixelTether 0.10.x: EXPERIMENTAL, pre-release, AI-generated, built and checked on PC only (not yet run on a console). / Núcleo de enlace Mupen64Plus-Next 1.4.1 para PixelTether 0.10.x: EXPERIMENTAL, pre-release, generado con IA, compilado y revisado solo en PC (aún sin probar en una consola).**

## English

- **Faster on low-power handhelds (RK3326, H700):** the bundled Mupen64Plus-Next is now built the way muOS builds it
  for its H700 handhelds: tuned for the Cortex-A53, aarch64 dynamic recompiler, link-time optimisation. The RK3326's
  Cortex-A35 runs the same instructions and benefits too. Same source (commit 8623e49) and same version string, so it
  links with 1.4.0 consoles; for the best result update every console.
- Together with PixelTether v0.10.17 (320x240 internal resolution, threaded renderer and the rest of muOS's N64 settings).

## Español

- **Más rápido en portátiles de baja potencia (RK3326, H700):** el Mupen64Plus-Next incluido ahora se compila como lo
  compila muOS para sus portátiles H700: ajustado a la Cortex-A53, recompilador dinámico aarch64 y optimización en el
  enlazado. La Cortex-A35 de la RK3326 ejecuta las mismas instrucciones y también se beneficia. Misma fuente (commit
  8623e49) y misma versión, así que enlaza con consolas en 1.4.0; para el mejor resultado actualiza todas las consolas.
- Junto con PixelTether v0.10.17 (resolución interna 320x240, renderizador en hilo aparte y el resto de los ajustes de
  N64 de muOS).
