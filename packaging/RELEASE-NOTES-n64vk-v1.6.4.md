**N64 Vulkan 1.6.4 for PixelTether: pre-release, AI-generated, tested on PC only (this version has not run on a console yet). / N64 Vulkan 1.6.4 para PixelTether: pre-release, generado con IA, probado solo en PC (esta versión aún no se ha probado en una consola).**

1.6.3 was run on an RG34XX-SP; this one only changes what is below. / La 1.6.3 se probó en una RG34XX-SP; esta solo cambia lo de abajo.

## English

- **Linked play compares the GPU driver itself.** Two versions of a driver may draw differently, and the games drift apart. Before, only the GPU's name was compared; now the build of the driver is too, whatever its file is called. Consoles that differ are told so; with *Fast* on both, most games link anyway.
- With malisx2 0.8.1 (the driver of SP Kit and of this app) it links with 1.6.0 to 1.6.3. With any other Vulkan driver, both consoles need 1.6.4, unless both use *Fast*.
- After a driver update, starts that failed with the old driver are forgotten, so the core tries the best way again.
- The emulation is the same. No governor is touched.

## Español

- **El enlace compara el driver de la GPU en sí.** Dos versiones de un driver pueden dibujar distinto, y las partidas se separan. Antes solo se comparaba el nombre de la GPU; ahora también la compilación del driver, se llame como se llame el archivo. A las consolas que difieren se les avisa; con *Fast* en las dos, la mayoría de los juegos enlazan igualmente.
- Con malisx2 0.8.1 (el driver de SP Kit y de esta app) enlaza con 1.6.0 a 1.6.3. Con cualquier otro driver Vulkan, las dos consolas necesitan la 1.6.4, salvo que ambas usen *Fast*.
- Tras actualizar el driver, se olvidan los arranques que fallaron con el anterior, y el núcleo vuelve a intentar la mejor forma.
- La emulación es la misma. No se toca ningún gobernador.
