**gpSP link core 1.1.0 for PixelTether 0.8.x: pre-release, AI-generated, not run on a physical console yet. / Core de enlace gpSP 1.1.0 para PixelTether 0.8.x: pre-release, generado con IA, aún sin probar en una consola física.**

## English

This release only updates the gpSP link core (GBA). The app stays **v0.8.2**: open *Status & diagnostics > Check for
update* and it offers this core alone (download, checks and rollback by the app). The zip below is for a manual
install.

### What's new
- **Wireless Adapter.** New value of *Link Cable Mode*: **Two local GBAs (Wireless Adapter)**. It works like *Two
  local GBAs* (each console also runs the other player's GBA and only buttons travel), but each GBA has a GBA
  Wireless Adapter instead of the link cable, for games that use the adapter. Choose it on both consoles.
- **L2** uses the adapter when *Link Cable Mode* is *GBA Wireless Adapter* or *Two local GBAs (Wireless Adapter)*;
  otherwise it uses the cable, as before.
- If the two consoles use different methods (or the other one runs an older core, which only has the cable), the
  link is refused with *"The consoles use different link methods: ..."*. Cable sessions are unchanged and still link
  with 1.0.x cores.
- When the link ends, the other adapter disappears at once, as if it went out of range.

### Evidence
Checked on PC (x86_64) and on arm64 under QEMU, with homebrew test ROMs written for this purpose (adapter handshake,
broadcast, connect and data both ways): the four GBAs stayed identical, the mismatch and the older-core cases are
refused, and the cable still links with the released 1.0.0 core. **Not yet checked with commercial games or on real
consoles.**

### Credit
Squirbie/handheld-link-cores (gba-gpsp-rfu) did earlier Wireless Adapter link work for gpSP. No code was taken from
it: the adapter is upstream gpSP's emulation (`rfu.c`, David Guillen Fandos, GPL-2.0-or-later), carried over
PixelTether's link.

### Files
| File | What it is for |
|---|---|
| `PixelTether-gpsp-v1.1.0-core.zip` | the core (aarch64 + armhf, glibc >= 2.28) and its .info, for manual install |
| `PixelTether-gpsp-v1.1.0-Source.zip` | source code snapshot (GPL-2.0 corresponding source) |

## Español

Esta versión solo actualiza el core de enlace gpSP (GBA). La app sigue en **v0.8.2**: abre *Diagnóstico y estado >
Buscar actualización* y te ofrecerá solo este core (la app lo descarga, lo comprueba y puede deshacerlo). El zip de
abajo es para instalarlo a mano.

### Novedades
- **Adaptador inalámbrico.** Nuevo valor de *Link Cable Mode*: **Two local GBAs (Wireless Adapter)**. Funciona como
  *Two local GBAs* (cada consola también ejecuta la GBA del otro jugador y solo viajan los botones), pero cada GBA
  lleva un adaptador inalámbrico de GBA (Wireless Adapter) en lugar del cable, para juegos que usan el adaptador.
  Elígelo en las dos consolas.
- **L2** usa el adaptador si *Link Cable Mode* es *GBA Wireless Adapter* o *Two local GBAs (Wireless Adapter)*; si
  no, usa el cable, como antes.
- Si las dos consolas usan métodos distintos (o la otra tiene un core anterior, que solo tiene el cable), el enlace
  se rechaza con *"Las consolas usan métodos de enlace distintos: ..."*. Las sesiones con cable no cambian y siguen
  enlazando con cores 1.0.x.
- Al terminar el enlace, el otro adaptador desaparece enseguida, como si se alejara.

### Evidencia
Probado en PC (x86_64) y en arm64 con QEMU, con ROMs de prueba homebrew escritas para esto (saludo del adaptador,
difusión, conexión y datos en los dos sentidos): las cuatro GBA siguieron idénticas, los casos de método distinto y
de core anterior se rechazan, y el cable sigue enlazando con el core 1.0.0 publicado. **Aún sin probar con juegos
comerciales ni en consolas reales.**

### Créditos
Squirbie/handheld-link-cores (gba-gpsp-rfu) hizo antes un trabajo de enlace con el adaptador inalámbrico para gpSP.
No se ha tomado código de ahí: el adaptador es la emulación de gpSP original (`rfu.c`, David Guillen Fandos,
GPL-2.0 o posterior), llevada por el enlace de PixelTether.
