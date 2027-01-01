**PixelTether v0.10.22: pre-release, AI-generated. N64 Vulkan was run on an RG34XX-SP (H700); the last fixes and the rest were tested on PC only. / PixelTether v0.10.22: pre-release, generado con IA. N64 Vulkan se probó en una RG34XX-SP (H700); los últimos arreglos y lo demás, solo en PC.**

## English

- **Three new cores**, downloaded with *Cores > Install and update cores* once this version is installed:
  - **N64 Vulkan**, for consoles that have a working Vulkan driver. The app looks for one and only then offers it.
  - **N64 OpenGL**, the same emulator for consoles without Vulkan.
  - **PS1 Vulkan**, for playing alone. PS1 link play stays with the usual PS1 core.
- **The app chooses the N64 core for your console.** The N64 cores are 64-bit only.
- **Speed or picture, as you like:** the core option *Picture or Speed* goes from Faithful to Fastest (320x240, the N64's own size).
- **Measured on an RG34XX-SP limited to 1416 MHz, in Fastest:** Conker's Bad Fur Day 96 to 97 % average speed (slow while it loads), Mario Kart
  64, Majora's Mask and Perfect Dark 98 %, Kirby 64 99 %. Not measured on an RK3326 (R36S) yet.
- **Fixed since the test builds:** the black level map in Kirby 64 when playing alone, and black gaps in the ground and sky of Kirby 64 and Banjo-Tooie
  that showed up with the PC's driver.
- **Known:** while linked, in Fast and Fastest, Kirby 64's level map is still black (A goes on). Linked consoles need the same N64 core; Vulkan and
  OpenGL also link with each other in Fast, in most games.
- No driver is installed or changed by this app. No governor is touched.

## Español

- **Tres cores nuevos**, que se descargan con *Cores > Instalar y actualizar cores* una vez instalada esta versión:
  - **N64 Vulkan**, para consolas que tienen un driver Vulkan que funciona. La app lo busca y solo entonces lo ofrece.
  - **N64 OpenGL**, el mismo emulador para consolas sin Vulkan.
  - **PS1 Vulkan**, para jugar solo. El enlace de PS1 sigue en el core de PS1 de siempre.
- **La app elige el core de N64 para tu consola.** Los cores de N64 son solo de 64 bits.
- **Velocidad o imagen, a tu gusto:** la opción del core *Picture or Speed* va de Faithful a Fastest (320x240, el tamaño propio de la N64).
- **Medido en una RG34XX-SP limitada a 1416 MHz, en Fastest:** Conker's Bad Fur Day 96 a 97 % de velocidad media (lento mientras carga), Mario
  Kart 64, Majora's Mask y Perfect Dark 98 %, Kirby 64 99 %. Aún sin medir en una RK3326 (R36S).
- **Arreglado desde las versiones de prueba:** el mapa de nivel en negro de Kirby 64 al jugar solo, y huecos negros en el suelo y el cielo de Kirby 64 y
  Banjo-Tooie que salían con el driver del PC.
- **Conocido:** en enlace, en Fast y Fastest, el mapa de nivel de Kirby 64 sigue en negro (con A continúa). Las consolas enlazadas necesitan el mismo core de
  N64; Vulkan y OpenGL también enlazan entre sí en Fast, en la mayoría de juegos.
- Esta app no instala ni cambia ningún driver. No toca ningún gobernador.
