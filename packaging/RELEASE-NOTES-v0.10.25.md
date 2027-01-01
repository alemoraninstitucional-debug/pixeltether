**PixelTether v0.10.25 for PixelTether: pre-release, AI-generated, tested on PC only (this version has not run on a console yet). / PixelTether v0.10.25 para PixelTether: pre-release, generado con IA, probado solo en PC (esta versión aún no se ha probado en una consola).**

## English

- **Vulkan and OpenGL side by side:** a console with a Vulkan driver now gets both N64 cores and both PS1 cores, and both are updated. Before, the OpenGL ones were left out there. Consoles without a driver get OpenGL alone, as before.
- **A Vulkan driver for consoles that have none:** if the kernel, GPU and system have all it needs, the app offers malisx2 0.8.1 (MIT, 5.9 MB). It is downloaded from this repository, verified, tested by drawing with it, and kept only if the picture is right. The system is not changed. A driver you already have (the system's, ARM's, SP Kit's) goes first. Which consoles: [docs/VULKAN-DRIVER.md](https://github.com/alemoraninstitucional-debug/pixeltether/blob/main/docs/VULKAN-DRIVER.md).
- After updating the app, use *Cores > Install and update cores*. Vulkan stays the default; choose OpenGL by game or folder in your console's list.
- No governor is touched: only PixelTether's own entries in muOS's lists are changed.

## Español

- **Vulkan y OpenGL a la vez:** una consola con driver Vulkan recibe ahora los dos cores de N64 y los dos de PS1, y los dos se actualizan. Antes, los de OpenGL se quedaban fuera. Las consolas sin driver reciben solo OpenGL, como antes.
- **Un driver Vulkan para las consolas que no tienen:** si el kernel, la GPU y el sistema tienen todo lo que necesita, la app ofrece malisx2 0.8.1 (MIT, 5,9 MB). Se descarga de este repositorio, se verifica, se prueba dibujando y solo se queda si la imagen sale bien. No cambia el sistema. Si ya tienes un driver (el del sistema, el de ARM o el de SP Kit), ese va primero. Qué consolas: [docs/VULKAN-DRIVER.md](https://github.com/alemoraninstitucional-debug/pixeltether/blob/main/docs/VULKAN-DRIVER.md).
- Después de actualizar la app, entra en *Cores > Instalar y actualizar cores*. Vulkan sigue siendo el predeterminado; elige OpenGL por juego o carpeta en la lista de tu consola.
- No se toca ningún gobernador: solo cambian las entradas propias de PixelTether en las listas de muOS.
