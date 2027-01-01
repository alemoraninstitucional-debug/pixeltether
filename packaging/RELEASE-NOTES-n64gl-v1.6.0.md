**N64 OpenGL 1.6.0 for PixelTether: pre-release, AI-generated, tested on PC only (this version has not run on a console yet). / N64 OpenGL 1.6.0 para PixelTether: pre-release, generado con IA, probado solo en PC (esta versión aún no se ha probado en una consola).**

## English

- **OpenGL gets what Vulkan had:** the core now draws in an OpenGL context of its own instead of the frontend's. A picture is shown when the GPU has it done, without the game waiting for it, and *Even Out Slow Frames* works here too (on; the controls answer a little later while there are slow frames). If that context cannot be made, or fails to draw, it goes back to the frontend's by itself.
- Same pictures and same game memory as before on the PC (16 games). **How much faster it is on a console is not measured yet:** turn on *Write Speed Report* in the core options and send the file if it is still slow.
- **Super Mario 64 (a modified, translated ROM) no longer freezes** after the intro with Mario's face. It asked the cartridge for odd addresses, which a real N64 rounds down; only games the emulator does not know get them as they ask.
- **Mario Kart 64 linked no longer stops after two seconds** saying that the consoles drifted apart (about one time in three). What the game was asking its controllers when the link began was not in the saved state. This also helps any other game.
- **Linked consoles must all have 1.6.0.** With an older one the core says that both need the same version.
- **Its name in the lists** is now *Parallel N64 OpenGL PixelTether*. Update the PixelTether app to 0.10.24 first; your choices by folder are kept.
- Install it with *Cores > Install and update cores* in PixelTether 0.10.24 or later. No governor is touched.

## Español

- **OpenGL recibe lo que ya tenía Vulkan:** el core dibuja ahora en un contexto OpenGL propio y no en el del frontend. La imagen se muestra cuando la GPU la termina, sin que el juego la espere, y *Even Out Slow Frames* también funciona aquí (activado; los controles responden un poco más tarde mientras haya fotogramas lentos). Si ese contexto no se puede crear o no llega a dibujar, vuelve solo al del frontend.
- Mismas imágenes y misma memoria del juego que antes en el PC (16 juegos). **Cuánto más rápido va en una consola aún no está medido:** activa *Write Speed Report* en las opciones del core y envía el archivo si sigue lento.
- **Super Mario 64 (una ROM modificada, traducida) ya no se congela** tras la introducción con la cara de Mario. Pedía al cartucho direcciones impares, que una N64 real redondea; solo los juegos que el emulador no conoce las reciben tal como las piden.
- **Mario Kart 64 enlazado ya no se corta a los dos segundos** diciendo que las consolas divergieron (una de cada tres veces, más o menos). El estado guardado no incluía lo que el juego preguntaba a sus mandos al empezar el enlace. Beneficia también a cualquier otro juego.
- **Las consolas enlazadas deben tener todas la 1.6.0.** Con una anterior, el core avisa de que ambas necesitan la misma versión.
- **Su nombre en las listas** es ahora *Parallel N64 OpenGL PixelTether*. Actualiza antes la app PixelTether a 0.10.24; se conserva lo elegido por carpeta.
- Se instala con *Cores > Instalar y actualizar cores* en PixelTether 0.10.24 o posterior. No se toca ningún gobernador.
