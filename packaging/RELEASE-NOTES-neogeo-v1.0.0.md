**PixelTether Link (FBNeo) 1.0.0 for PixelTether 0.8.x: pre-release, AI-generated, not run on a physical console yet. / PixelTether Link (FBNeo) 1.0.0 para PixelTether 0.8.x: pre-release, generado con IA, aún sin probar en una consola física.**

## English

A new link core for two-player Neo Geo games over a PixelTether link. The app stays **v0.8.2**: open *Status &
diagnostics > Check for update* and it offers this core (download, checks and install by the app). The zip below is
for a manual install.

### How it works
- It runs your stock emulator core, FBNeo (`fbneo_libretro.so`; Geolith if FBNeo is missing), which must already be installed in RetroArch. Both consoles run
  the same game in lockstep: only the pads travel. The host is **Player 1**, the guest **Player 2**.
- Link both consoles in PixelTether, open the same game on both with this core and press **L2** on both. L2 while
  waiting cancels; L2 while linked ends the link on both. Opening the menu, reset, loading a state or a cheat also
  end it.
- When the link starts, the host's game (its current state and save memory) and its core options are copied to the
  guest. When it ends, the guest goes back to its own game exactly where it was, and the guest's own save memory is
  what RetroArch sees and saves during the link.
- Both consoles must have the same emulator core and version and the very same ROM file (compared by sha256);
  otherwise the link is refused with a clear message. Both consoles compare a hash of the game every 2 seconds; if
  they ever differ, the link ends with a message.
- **Neo Geo BIOS:** needs your own `neogeo.zip` in the BIOS folder (or `BIOS/fbneo/`, or next to the game); PixelTether never includes it. Without it the core shows *"Neo Geo needs neogeo.zip ..."* and L2 does not start a link. Both consoles must have the same `neogeo.zip` (compared by sha256). The Neo Geo mode (for example AES) is the host's FBNeo option, copied to the guest for the link.

### Evidence
NOT run with FBNeo or any Neo Geo game: no free Neo Geo content exists (the BIOS is copyrighted). Checked on x86_64 with the NES stock core standing in for FBNeo: missing neogeo.zip notice, different neogeo.zip refused, same neogeo.zip links (identical state hashes). Treat it as untested with real games. **Not yet checked with commercial games or on real consoles.**

### Files
| File | What it is for |
|---|---|
| `PixelTether-neogeo-v1.0.0-core.zip` | the link core (aarch64 + armhf, glibc >= 2.28) and its .info, for manual install |
| `PixelTether-neogeo-v1.0.0-Source.zip` | source code snapshot (GPL-2.0 corresponding source) |

## Español

Un core de enlace nuevo para jugar a dos con juegos de Neo Geo mediante un enlace de PixelTether. La app sigue en
**v0.8.2**: abre *Diagnóstico y estado > Buscar actualización* y te ofrecerá este core (la app lo descarga, lo comprueba
y lo instala). El zip de abajo es para instalarlo a mano.

### Cómo funciona
- Usa tu core emulador original, FBNeo (`fbneo_libretro.so`; Geolith si falta FBNeo), que ya debe estar instalado en RetroArch. Las dos consolas
  ejecutan el mismo juego sincronizadas: solo viajan los mandos. El anfitrión es el **Jugador 1** y el invitado el
  **Jugador 2**.
- Enlaza las dos consolas en PixelTether, abre el mismo juego en las dos con este core y pulsa **L2** en las dos. L2
  mientras espera cancela; L2 con el enlace activo lo termina en las dos. Abrir el menú, reiniciar, cargar un estado
  o un truco también lo terminan.
- Al empezar el enlace se copian al invitado el juego del anfitrión (su estado y su memoria de guardado) y sus
  opciones del core. Al terminar, el invitado vuelve a su propio juego tal como estaba, y durante el enlace RetroArch
  ve y guarda la memoria de guardado propia del invitado.
- Las dos consolas deben tener el mismo core emulador y versión y exactamente la misma ROM (se compara su sha256); si
  no, el enlace se rechaza con un mensaje claro. Cada 2 segundos las dos consolas comparan un hash del juego; si
  alguna vez difieren, el enlace termina con un mensaje.
- **BIOS de Neo Geo:** necesita tu propia `neogeo.zip` en la carpeta de BIOS (o en `BIOS/fbneo/`, o junto al juego); PixelTether nunca la incluye. Sin ella el core muestra *"Neo Geo necesita neogeo.zip ..."* y L2 no inicia el enlace. Las dos consolas deben tener la misma `neogeo.zip` (se compara su sha256). El modo de Neo Geo (por ejemplo AES) es la opción de FBNeo del anfitrión, copiada al invitado durante el enlace.

### Evidencia
NO se ha ejecutado con FBNeo ni con ningún juego de Neo Geo: no existe contenido libre de Neo Geo (la BIOS tiene copyright). Probado en x86_64 con el core de NES en lugar de FBNeo: aviso si falta neogeo.zip, neogeo.zip distinta rechazada, misma neogeo.zip enlaza (hashes de estado idénticos). Considéralo sin probar con juegos reales. **Aún sin probar con juegos comerciales ni en consolas reales.**
