**PS1 OpenGL 1.6.1 for PixelTether: pre-release, AI-generated, tested on PC and with a console's Mali driver in an emulator; this version has not run on a console yet. / PS1 OpenGL 1.6.1 para PixelTether: pre-release, generado con IA, probado en PC y con el driver Mali de una consola en un emulador; esta versión aún no se ha probado en una consola.**

## English

- **Fixes the crash of 1.6.0.** On a RG34XX-SP it closed the frontend (RetroArch and Pickles alike) soon after the SwanStation logo. With *Even Out Slow Frames* at work, two threads wanted the same OpenGL context at once. **If you have 1.6.0, please update.**
- **The GPU and the emulator now work at the same time.** Mali's driver made the emulator wait for each picture to be drawn. The picture is now copied by a compute shader, straight from the console's video memory. With that driver, in Gran Turismo: from 4 to 1.2 submissions to the GPU per frame, and nearly no waiting. **How much faster it is on a console is not measured yet.**
- **Starts sooner:** all shaders are kept after the first start, and none is compiled in the middle of a game. The first start takes a little longer, once.
- If 1.6.0 had fallen back to a slower way of drawing after its crashes, this version starts afresh.
- Same pictures as before on the PC. It links with 1.6.0 and with PS1 Vulkan.
- Install it with *Cores > Install and update cores* in PixelTether 0.10.24 or later. No governor is touched.

## Español

- **Corrige el cierre de la 1.6.0.** En una RG34XX-SP cerraba el frontend (tanto RetroArch como Pickles) poco después del logo de SwanStation. Con *Even Out Slow Frames* en marcha, dos hilos querían el mismo contexto OpenGL a la vez. **Si tienes la 1.6.0, actualiza.**
- **La GPU y el emulador trabajan ahora a la vez.** El driver de Mali hacía esperar al emulador a que se dibujara cada imagen. Ahora la copia un compute shader, directamente desde la memoria de vídeo de la consola. Con ese driver, en Gran Turismo: de 4 a 1.2 envíos a la GPU por fotograma y casi ninguna espera. **Cuánto más rápido va en una consola aún no está medido.**
- **Arranca antes:** todos los shaders se guardan tras el primer arranque y ninguno se compila en plena partida. El primer arranque tarda un poco más, una sola vez.
- Si la 1.6.0 había pasado a una forma de dibujar más lenta tras sus cierres, esta versión empieza de cero.
- Mismas imágenes que antes en el PC. Enlaza con la 1.6.0 y con PS1 Vulkan.
- Se instala con *Cores > Instalar y actualizar cores* en PixelTether 0.10.24 o posterior. No se toca ningún gobernador.
