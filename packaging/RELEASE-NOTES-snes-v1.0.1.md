**PixelTether Link (Snes9x) 1.0.1 for PixelTether 0.8.x: pre-release, AI-generated, not run on a physical console yet. / PixelTether Link (Snes9x) 1.0.1 para PixelTether 0.8.x: pre-release, generado con IA, aún sin probar en una consola física.**

## English

Fix for the SNES / Super Famicom link core. The app stays **v0.8.2**: *Status & diagnostics > Check for update* offers it.

### What changed
- RetroArch's SRAM autosave keeps the save memory pointer from when the game loaded. In 1.0.0, during a link that
  pointer showed the host's save memory on the guest, so an autosave could write the host's save into the guest's
  `.srm`. 1.0.1 gives RetroArch a buffer of its own: frozen at the guest's own save memory while linked, back to
  following the game when the link ends.
- A `.srm` loaded by RetroArch after the game starts now reaches the stock core through that buffer.
- The link protocol is unchanged: 1.0.0 and 1.0.1 link with each other (updating both is still recommended).

### Evidence
x86_64 with Snes9x built from libretro source and a homebrew test ROM (this core was not run on arm64; the shared link code was, with the NES core). The test keeps the pointer from load time like RetroArch: 1.0.0 fails it, 1.0.1 passes. RetroArch itself was not run. **Not yet checked with commercial games or on real consoles.**

### Files
| File | What it is for |
|---|---|
| `PixelTether-snes-v1.0.1-core.zip` | the link core (aarch64 + armhf, glibc >= 2.28) and its .info, for manual install |
| `PixelTether-snes-v1.0.1-Source.zip` | source code snapshot (GPL-2.0 corresponding source) |

## Español

Corrección del core de enlace de SNES / Super Famicom. La app sigue en **v0.8.2**: *Diagnóstico y estado > Buscar actualización* lo ofrece.

### Qué cambia
- El autoguardado de SRAM de RetroArch conserva el puntero a la memoria de guardado de cuando se cargó el juego. En
  1.0.0, durante un enlace ese puntero mostraba en el invitado la memoria de guardado del anfitrión, así que un
  autoguardado podía escribir la partida del anfitrión en el `.srm` del invitado. 1.0.1 le da a RetroArch un búfer
  propio: congelado con la memoria de guardado del invitado durante el enlace y que vuelve a seguir al juego al terminar.
- Un `.srm` que RetroArch carga después de iniciar el juego ahora llega al core original a través de ese búfer.
- El protocolo de enlace no cambia: 1.0.0 y 1.0.1 se enlazan entre sí (aun así conviene actualizar las dos).

### Evidencia
x86_64 con Snes9x compilado desde el código de libretro y una ROM de prueba homebrew (este core no se ejecutó en arm64; el código de enlace compartido sí, con el core de NES). La prueba conserva el puntero desde la carga como RetroArch: 1.0.0 falla, 1.0.1 la pasa. RetroArch en sí no se ejecutó. **Aún sin probar con juegos comerciales ni en consolas reales.**
