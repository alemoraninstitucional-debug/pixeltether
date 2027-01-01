**N64 OpenGL 1.6.1 for PixelTether: pre-release, AI-generated, tested on PC and with a console's Mali driver in an emulator; this version has not run on a console yet. / N64 OpenGL 1.6.1 para PixelTether: pre-release, generado con IA, probado en PC y con el driver Mali de una consola en un emulador; esta versión aún no se ha probado en una consola.**

## English

- **Fixes two crashes of 1.6.0.** With *Even Out Slow Frames* at work, two threads wanted the same OpenGL context at once. And in games whose black left edge is cut, the link core read a little past the end of the picture. **If you have 1.6.0, please update.**
- **Less work for the GPU.** The picture is copied by a compute shader, without the extra pass and the wait that Mali's driver made of it: with that driver, in one game, from 2.0 to 1.2 submissions to the GPU per frame. Some waiting for the GPU is left. **How much faster it is on a console is not measured yet.**
- If 1.6.0 had fallen back to a slower way of drawing after a crash, this version starts afresh.
- Same pictures as before on the PC (3 games). It links with 1.6.0 and with N64 Vulkan 1.6.x.
- Install it with *Cores > Install and update cores* in PixelTether 0.10.24 or later. No governor is touched.

## Español

- **Corrige dos cierres de la 1.6.0.** Con *Even Out Slow Frames* en marcha, dos hilos querían el mismo contexto OpenGL a la vez. Y en los juegos a los que se les recorta el borde izquierdo negro, el núcleo de enlace leía un poco más allá del final de la imagen. **Si tienes la 1.6.0, actualiza.**
- **Menos trabajo para la GPU.** La imagen la copia un compute shader, sin la pasada extra ni la espera que añadía el driver de Mali: con ese driver, en un juego, de 2.0 a 1.2 envíos a la GPU por fotograma. Aún quedan algunas esperas a la GPU. **Cuánto más rápido va en una consola aún no está medido.**
- Si la 1.6.0 había pasado a una forma de dibujar más lenta tras un cierre, esta versión empieza de cero.
- Mismas imágenes que antes en el PC (3 juegos). Enlaza con la 1.6.0 y con N64 Vulkan 1.6.x.
- Se instala con *Cores > Instalar y actualizar cores* en PixelTether 0.10.24 o posterior. No se toca ningún gobernador.
