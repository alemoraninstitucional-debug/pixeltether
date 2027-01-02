**N64 OpenGL 1.6.6 for PixelTether: pre-release, AI-generated, tested on PC, not run on a console. / N64 OpenGL 1.6.6 para PixelTether: pre-release, generado con IA, probado en PC, sin ejecutar en una consola.**

## English

- **Fewer calls to the graphics driver.** Drawings that follow each other with nothing changed between are sent as one, and texture units the game never used are left alone. Calls in a frame, with the real Mali driver emulated on the PC: Star Fox 64 553 to 237 (its drawings, 163 to 22), Banjo-Kazooie 244 to 189, Conker 283 to 228, GoldenEye 410 to 345. This change leaves the pictures the same in 19 games, eight of them Rare's.
- **Light shaders for nearly all that is drawn** (about 97 %), instead of the one that can do everything.
- **The N64's own depths are respected:** Conker's shadow appears, and in the eight games where the picture changes it is nearer to the Vulkan core's.
- **The picture comes one frame sooner** (about 17 ms) where the console has time to spare: it used to wait for the next frame even when the GPU was done. Measured on the PC from a button to the picture it changes: GoldenEye, Super Smash Bros. and Kirby 64. With a GPU too slow for it, all stays as it was. Not while slow frames are being evened out.
- ***Even Out Slow Frames* delays the controls less:** it starts one frame ahead, not two, and stops about two seconds after the heavy scene, not fifteen.
- It links with 1.6.5. Speed and battery on a console are not measured. No governor is touched.
- Install it with *Cores > Install and update cores*.

## Español

- **Menos llamadas al driver gráfico.** Los dibujos seguidos sin ningún cambio entre ellos se envían como uno, y no se tocan las unidades de textura que el juego nunca usó. Llamadas por cuadro, con el driver Mali real emulado en el PC: Star Fox 64, de 553 a 237 (sus dibujos, de 163 a 22); Banjo-Kazooie, de 244 a 189; Conker, de 283 a 228; GoldenEye, de 410 a 345. Este cambio deja iguales las imágenes de 19 juegos, ocho de ellos de Rare.
- **Shaders ligeros para casi todo lo que se dibuja** (cerca del 97 %), en vez del que sirve para todo.
- **Se respetan las profundidades propias del N64:** aparece la sombra de Conker, y en los ocho juegos donde cambia la imagen queda más cerca de la del core Vulkan.
- **La imagen sale un cuadro antes** (unos 17 ms) cuando a la consola le sobra tiempo: antes esperaba al cuadro siguiente aunque la GPU ya hubiera terminado. Medido en el PC desde el botón hasta la imagen que cambia: GoldenEye, Super Smash Bros. y Kirby 64. Con una GPU demasiado lenta para eso, todo queda como estaba. No actúa mientras se emparejan cuadros lentos.
- ***Even Out Slow Frames* retrasa menos los controles:** empieza con un cuadro de adelanto, no dos, y para unos dos segundos después de la escena pesada, no quince.
- Enlaza con la 1.6.5. La velocidad y la batería en una consola no están medidas. No se toca ningún gobernador.
- Se instala con *Cores > Instalar y actualizar cores*.
