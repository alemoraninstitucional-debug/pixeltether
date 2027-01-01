**PS1 Vulkan 1.5.0 for PixelTether: pre-release, AI-generated, tested on PC only (not yet run on a console). / PS1 Vulkan 1.5.0 para PixelTether: pre-release, generado con IA, probado solo en PC (aún sin probar en una consola).**

## English

- SwanStation for consoles with a working Vulkan driver. 64 and 32-bit.
- **Link play:** it links with itself and with PS1 OpenGL, 2 consoles directly or up to 4 in a phone room. It does not link with the old PS1 core (PCSX-ReARMed), which it replaces.
- **Your memory cards come along:** the app copies them from the old core. Save states are of another emulator and do not.
- All consoles need the same game file and the same BIOS file, or none: then the free one built in is used.
- **Less work for the processor:** waiting for the next picture is skipped up to the next thing that happens, silent sound channels are left out, and a picture that has not changed is not drawn or copied again. In 5 games it takes 21 to 74% less work than the same emulator without this, by simulation; RAM, state, sound and pictures are the same.
- SwanStation asks more of the processor than the old core, and more while linked. How it runs on an RK3326 or an H700 has not been measured.
- **Not linked, everything works:** save, load, reset, cheats, fast forward. **Linked, all of it is off** until the link ends, and both consoles keep the same speed. Also in muOS's Pickles.
- R3 is the link button; L2 and R2 are the pad's.
- Install it with *Cores > Install and update cores* in PixelTether 0.10.23 or later. Linked consoles must all have this version.
- **Logs are optional and off:** the core no longer writes files next to your games. Turn on *PixelTether: Write Logs* in the core options to report a problem.

## Español

- SwanStation para consolas con un driver Vulkan que funcione. 64 y 32 bits.
- **Enlace:** enlaza consigo mismo y con PS1 OpenGL, 2 consolas directamente o hasta 4 en una sala del celular. No enlaza con el core viejo de PS1 (PCSX-ReARMed), al que sustituye.
- **Tus tarjetas de memoria vienen contigo:** la app las copia del core viejo. Los estados guardados son de otro emulador y no sirven.
- Todas las consolas necesitan el mismo archivo de juego y el mismo archivo de BIOS, o ninguno: entonces se usa la libre integrada.
- **Menos trabajo para el procesador:** la espera hasta la siguiente imagen se salta hasta lo próximo que ocurra, los canales de sonido callados no se calculan, y una imagen que no cambió no se vuelve a dibujar ni a copiar. En 5 juegos hace entre un 21 y un 74 % menos de trabajo que el mismo emulador sin esto, en simulación; RAM, estado, sonido e imágenes son iguales.
- SwanStation pide más al procesador que el core viejo, y más en enlace. Aún no se ha medido cómo va en una RK3326 o una H700.
- **Sin enlace funciona todo:** guardar, cargar, reiniciar, trucos, avance rápido. **En enlace todo eso se bloquea** hasta que termina, y las dos consolas llevan la misma velocidad. También en Pickles de muOS.
- R3 es el botón de enlace; L2 y R2 son los del mando.
- Se instala con *Cores > Instalar y actualizar cores* en PixelTether 0.10.23 o posterior. Las consolas enlazadas deben tener todas esta versión.
- **Los registros son opcionales y vienen apagados:** el core ya no crea archivos junto a tus juegos. Activa *PixelTether: Write Logs* en las opciones del core para informar de un problema.
