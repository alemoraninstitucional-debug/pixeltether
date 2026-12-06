**Gambatte link core 1.1.0 for PixelTether 0.8.x: pre-release, AI-generated, not run on a physical console yet. / Core de enlace Gambatte 1.1.0 para PixelTether 0.8.x: pre-release, generado con IA, aún sin probar en una consola física.**

## English

This release only updates the Gambatte link core (GB/GBC). The app stays **v0.8.2**: open *Status & diagnostics >
Check for update* and it offers this core alone (download, checks and rollback by the app). The zip below is for a
manual install.

### What's new
- **Infrared (GBC).** New core option *Infrared (GBC)* (off by default). Turn it on in both consoles and the Game
  Boy Color infrared port travels over the same connection as the link cable: one L2 press links both. Cable and
  infrared work together in the same session.
- **Link Cable (PixelTether).** New core option (on by default). Turn it off to use infrared only. With both
  options off the cable is used.
- If only one console has infrared on (or the other runs an older core), it shows *"Infrared is off on the other
  console (or its core is older than 1.1.0)."* and the cable keeps working. With infrared off the core behaves
  exactly like 1.0.x.
- Infrared needs very precise timing: while a game reads the infrared port, a console may pause for an instant until
  the other one catches up. On slow or distant Wi-Fi, infrared screens can stutter.

### Evidence
Checked on PC (x86_64) and on arm64 under QEMU, with homebrew test ROMs written for this purpose: every option
combination, cable and infrared in the same session, and this core against the released 1.0.0 core. **Not yet
checked with commercial games or on real consoles.**

### Credit
The infrared approach (time-stamped port reports, one meet that ties both timelines, a small fixed lag, pausing the
reader) follows Squirbie/handheld-link-cores, gb-gambatte-link patches 0002-0005 (GPL-2.0). The code is a separate
implementation over PixelTether's authenticated link.

### Files
| File | What it is for |
|---|---|
| `PixelTether-gambatte-v1.1.0-core.zip` | the core (aarch64 + armhf, glibc >= 2.28) and its .info, for manual install |
| `PixelTether-gambatte-v1.1.0-Source.zip` | source code snapshot (GPL-2.0 corresponding source) |

## Español

Esta versión solo actualiza el core de enlace Gambatte (GB/GBC). La app sigue en **v0.8.2**: abre *Diagnóstico y
estado > Buscar actualización* y te ofrecerá solo este core (la app lo descarga, lo comprueba y puede deshacerlo).
El zip de abajo es para instalarlo a mano.

### Novedades
- **Infrarrojo (GBC).** Nueva opción del core *Infrarrojo (GBC)* (apagada por defecto). Actívala en las dos consolas
  y el puerto de infrarrojos de Game Boy Color viaja por la misma conexión que el cable de enlace: una pulsación de
  L2 enlaza los dos. Cable e infrarrojo funcionan a la vez en la misma sesión.
- **Cable de enlace (PixelTether).** Nueva opción del core (activada por defecto). Desactívala para usar solo
  infrarrojos. Con las dos opciones desactivadas se usa el cable.
- Si solo una consola tiene el infrarrojo activado (o la otra usa un core anterior), aparece *"El infrarrojo está
  apagado en la otra consola (o su core es anterior a 1.1.0)."* y el cable sigue funcionando. Con el infrarrojo
  apagado el core se comporta igual que 1.0.x.
- El infrarrojo necesita una sincronización muy precisa: mientras un juego lee el puerto de infrarrojos, una consola
  puede pararse un instante hasta que la otra la alcance. Con un Wi-Fi lento o lejano, las pantallas de infrarrojos
  pueden ir a tirones.

### Evidencia
Probado en PC (x86_64) y en arm64 con QEMU, con ROMs de prueba homebrew escritas para esto: todas las combinaciones
de opciones, cable e infrarrojo en la misma sesión, y este core contra el core 1.0.0 publicado. **Aún sin probar con
juegos comerciales ni en consolas reales.**

### Créditos
El método del infrarrojo (informes del puerto con marca de tiempo, un encuentro que une las dos líneas de tiempo, un
pequeño retardo fijo y pausar al lector) sigue a Squirbie/handheld-link-cores, parches 0002-0005 de gb-gambatte-link
(GPL-2.0). El código es una implementación aparte sobre el enlace autenticado de PixelTether.
