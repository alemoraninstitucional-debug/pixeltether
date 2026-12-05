# PixelTether v0.8.1 — Manual

**Plug & Play & Transfer** · For GB/GBC/GBA games · English first, [Español abajo](#español)

> Status: v0.8.1 pre-release, AI-generated. Built and tested on PC, under QEMU and with simulated firmware; v0.8.0
> is being tested on three real consoles (RG353V / dArkOS, Miyoo Flip / Knulli, RG35XX-H / muOS). Nothing new in
> v0.8.1 has run on a real console yet. PixelTether does not include games or BIOS files. The
> [README](../README.md) has the full guide with pictures; this page is the short version.

---

## English

### 1. What it does
PixelTether connects two handhelds so GB/GBC/GBA games can use their link-cable features over a USB-C cable or
Wi-Fi. It has the **PixelTether app** (connects the consoles, installs the cores, diagnostics) and two link cores:
**gpSP PixelTether** (GBA, *Two local GBAs*) and **Gambatte PixelTether** (GB/GBC, *Direct Link Auto*). Its mascot,
**Pixelthe**, greets you on the Connection status screen and warns you about risky cables.

### 2. Install
- **muOS**: install `PixelTether-v0.8.1.muxapp` from *Applications > Archive Manager*.
- **PortMaster firmwares** (ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC, UnofficialOS...): copy `pixeltether.zip` into
  PortMaster's `autoinstall` folder, or unzip it into the ports folder. Paths per firmware:
  [README > Install by firmware](../README.md#install-by-firmware).
- Then open **Cores > Install / update cores** in the app on both consoles.

### 3. Connect two consoles
Choose the same method on both: **Wi-Fi** (Wi-Fi Direct style, no router), **Cable** (USB-C, lowest latency),
**AP & LAN** (local hotspot or the same home Wi-Fi).
- **Cable:** OTG port of the console that gives power → DC (charging) port of the other. **Never OTG to OTG.** A
  popup with a scared Pixelthe reminds you every time (A = continue, B = back).
- **R36S and RK3326 consoles with a legacy port** (yellow ⚠ badge on the Cable tile): never port to port with another
  such console; see [README > ⚠️ WARNING: R36S USERS](../README.md#r36s-warning).
- **Exit keeping connection** leaves the link up so you can start the game; **Disconnect** ends it.

### 4. Play
- **GBA (gpSP):** *Quick Menu > Core Options > Link Cable Mode > Two local GBAs*, then *Start Link Connection* on
  both consoles, or just press **L2** on both.
- **GB/GBC (Gambatte):** *Core Options > Game Link Mode > Direct Link Auto* on both, or press **L2** on both.
- **L2** (both cores): not linked → start and wait (the game pauses); waiting → cancel; linked → end the link on both.
  **R2** is never used by the cores: it stays whatever RetroArch makes it (e.g. fast-forward).
- Opening the RetroArch menu, save/load state, fast-forward, rewind, cheats or reset end the link on both consoles
  first; each console keeps playing alone.

### 5. When something goes wrong
- *Status & diagnostics > Diagnostics > Save full report* writes `pixeltether-diag.txt` (anonymised; includes the
  *Port type*). Core logs: `<ROM folder>/pixeltether-logs/core-gpsp.log` / `core-gambatte.log` (Gambatte logs why
  the link closed and whether both consoles run the same game).
- Report in the [compatibility thread](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1).
  Known issues: [KNOWN-ISSUES.md](KNOWN-ISSUES.md).

---

## Español

### 1. Qué hace
PixelTether conecta dos portátiles para que los juegos de GB/GBC/GBA usen sus funciones de cable link por un cable
USB-C o por Wi-Fi. Tiene la **app PixelTether** (conecta las consolas, instala los cores, diagnóstico) y dos cores de
enlace: **gpSP PixelTether** (GBA, *Two local GBAs*) y **Gambatte PixelTether** (GB/GBC, *Direct Link Auto*). Su
mascota, **Pixelthe**, te saluda en la pantalla de Estado de la conexión y te avisa de los cables peligrosos.

### 2. Instalar
- **muOS**: instala `PixelTether-v0.8.1.muxapp` desde *Aplicaciones > Archive Manager*.
- **Firmwares con PortMaster** (ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC, UnofficialOS...): copia `pixeltether.zip`
  a la carpeta `autoinstall` de PortMaster, o descomprímelo en la carpeta de ports. Rutas por firmware:
  [README > Instalación por firmware](../README.md#instalación-por-firmware).
- Después abre **Cores > Instalar / actualizar cores** en la app en las dos consolas.

### 3. Conectar dos consolas
Elige el mismo método en las dos: **Wi-Fi** (estilo Wi-Fi Direct, sin router), **Cable** (USB-C, menor latencia),
**AP y LAN** (punto de acceso local o la misma Wi-Fi de casa).
- **Cable:** puerto OTG de la consola que da energía → puerto DC (carga) de la otra. **Nunca OTG con OTG.** Una
  ventana con un Pixelthe asustado lo recuerda cada vez (A = continuar, B = atrás).
- **R36S y consolas RK3326 con puerto heredado** (insignia amarilla ⚠ en el icono Cable): nunca puerto a puerto con
  otra consola igual; ver [README > ⚠️ ADVERTENCIA: USUARIOS DE R36S](../README.md#advertencia-r36s).
- **Salir manteniendo la conexión** deja el enlace activo para abrir el juego; **Desconectar** lo termina.

### 4. Jugar
- **GBA (gpSP):** *Menú rápido > Opciones del core > Link Cable Mode > Two local GBAs* y después *Start Link
  Connection* en las dos consolas, o simplemente pulsa **L2** en las dos.
- **GB/GBC (Gambatte):** *Opciones del core > Game Link Mode > Direct Link Auto* en las dos, o pulsa **L2** en las dos.
- **L2** (los dos cores): sin enlace → empieza y espera (el juego se pausa); esperando → cancela; enlazado → cierra el
  enlace en las dos. Los cores nunca usan **R2**: queda para lo que RetroArch le asigne (p. ej. avance rápido).
- Abrir el menú de RetroArch, guardar/cargar estado, avance rápido, rebobinar, trucos o reset cierran antes el enlace
  en las dos consolas; cada una sigue jugando sola.

### 5. Si algo falla
- *Diagnóstico y estado > Diagnóstico > Guardar informe completo* escribe `pixeltether-diag.txt` (anonimizado;
  incluye el *Tipo de puerto*). Registros de los cores: `<carpeta de ROMs>/pixeltether-logs/core-gpsp.log` /
  `core-gambatte.log` (Gambatte registra por qué se cerró el enlace y si las dos consolas tienen el mismo juego).
- Informa en el [hilo de compatibilidad](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1).
  Problemas conocidos: [KNOWN-ISSUES.md](KNOWN-ISSUES.md).
