**PS1 Vulkan 1.6.6 for PixelTether: pre-release, AI-generated, tested on PC, not run on a console. / PS1 Vulkan 1.6.6 para PixelTether: pre-release, generado con IA, probado en PC, sin ejecutar en una consola.**

## English

- **Less memory traffic for the GPU:** in the games tested, what it loads for each submission fell from 0.73-1.58 MB to 0.12-0.20, and what it stores from 1.05-1.96 to 0.47-0.72 (worked out on the PC). The pictures are the same.
- **The picture comes one frame sooner** (about 17 ms) where the console has time to spare: it used to wait for the next frame even when the GPU was done. Measured on the PC from a button to the picture it changes: Tekken 3. With a GPU too slow for it, all stays as it was. Not while slow frames are being evened out.
- ***Even Out Slow Frames* delays the controls less:** it starts one frame ahead, not two, and stops about two seconds after the heavy scene, not fifteen.
- It links with 1.6.5. Speed and battery on a console are not measured. No governor is touched.
- Install it with *Cores > Install and update cores*.

## Español

- **Menos tráfico de memoria para la GPU:** en los juegos probados, lo que carga por envío bajó de 0,73-1,58 MB a 0,12-0,20, y lo que guarda, de 1,05-1,96 a 0,47-0,72 (calculado en el PC). Las imágenes son las mismas.
- **La imagen sale un cuadro antes** (unos 17 ms) cuando a la consola le sobra tiempo: antes esperaba al cuadro siguiente aunque la GPU ya hubiera terminado. Medido en el PC desde el botón hasta la imagen que cambia: Tekken 3. Con una GPU demasiado lenta para eso, todo queda como estaba. No actúa mientras se emparejan cuadros lentos.
- ***Even Out Slow Frames* retrasa menos los controles:** empieza con un cuadro de adelanto, no dos, y para unos dos segundos después de la escena pesada, no quince.
- Enlaza con la 1.6.5. La velocidad y la batería en una consola no están medidas. No se toca ningún gobernador.
- Se instala con *Cores > Instalar y actualizar cores*.
