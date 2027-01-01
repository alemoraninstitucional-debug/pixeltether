# PixelTether — Manual (console app v0.10.27)

**Plug & Play & Transfer** · For GB/GBC/GBA, NES, SNES, Neo Geo, N64 and PS1 games · English first, [Español abajo](#español)

> Status: pre-release, AI-generated. Built and tested on PC, under QEMU and with simulated firmware; field reports from
> four real consoles (RG353V / dArkOS, RG34XX-SP / muOS, Miyoo Flip / Knulli, RG35XX-H / muOS). PixelTether does not include games or BIOS files. The
> [README](../README.md) has the full guide with pictures; this page is the short version.

---

## English

### 1. What it does
PixelTether connects two handhelds so GB/GBC/GBA games can use their link-cable features over a USB-C cable or
Wi-Fi, and so that two consoles can play the same NES, SNES, Neo Geo, N64 or PS1 game. It has the **PixelTether app** (connects the consoles, installs the cores, diagnostics) and link cores. Two come with the app:
**gpSP PixelTether** (GBA, *Two local GBAs*) and **Gambatte PixelTether** (GB/GBC, *Direct Link Auto*). Its mascot,
**Pixelthe**, greets you on the Connection status screen and warns you about risky cables.

### 2. Install
- **muOS**: install `PixelTether-v0.10.27.muxapp` from *Applications > Archive Manager*.
- **PortMaster firmwares** (ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC, UnofficialOS...): copy `pixeltether.zip` into
  PortMaster's `autoinstall` folder, or unzip it into the ports folder. Paths per firmware:
  [README > Install by firmware](../README.md#install-by-firmware).
- Then open **Cores > Install / update cores** in the app on both consoles. Leftover copies of older PixelTether
  versions are removed by themselves (only ours, never stock cores); *Diagnostics* shows **Cores installed: N**.
- Each core has its own version (*Settings & status*: *"Cores: gpSP 2.3.14 OK / Gambatte 1.4.1 OK"*). *Check for
  update* also finds new core versions and then downloads only those cores (*"Only cores: ..."*); after it the cores
  are installed into RetroArch as usual. If a core is marked **!**, **Repair cores** puts the right copy back.

### 3. Connect two consoles
Choose the same method on both: **Wi-Fi** (Wi-Fi Direct style, no router), **Cable** (USB-C, lowest latency),
**AP & LAN** (local hotspot or the same home Wi-Fi).
- **Wi-Fi:** on one console **Create room** (it waits: *"Waiting... I'm <name>"*), on the other **Search rooms**
  and pick **Join <name>** (each room is a floating Pixelthe). The room asks *"<name> wants to link. Accept?"*:
  A = yes, B = no. B on the room closes it.
- **Connection mode** (after any Wi-Fi link, not USB): **Normal** (no change), **Optimized** (default: game packets
  first, no background scans, power saving untouched) or **Turbo** (also Wi-Fi power saving off: more battery; asks
  first). A or B keeps the highlighted mode; change it later in *Settings & status > Network optimization*.
- **Wi-Fi** (*Settings & status > Wi-Fi*, v0.8.3): Wi-Fi on/off, the current network (name, IP, signal), *Search
  networks* and join (on-screen keyboard for the password: D-pad, A types, B deletes, X shows / hides, Y layout, Start
  confirms, Select cancels), *Other network...* for hidden ones, *Forget network*. Saved the firmware's own way; the
  password is never in a command line or a log. Unsupported firmware tools: *"Use your system's Wi-Fi settings"*.
- **Wi-Fi band** (*Settings & status > Wi-Fi*): 2.4 GHz (default, most compatible) or 5 GHz (usually less interference
  and latency, shorter range through walls) for the rooms this console creates. Greyed out only when the radio cannot
  host a 5 GHz room (*"Your Wi-Fi cannot create rooms on 5 GHz"*). The Wi-Fi country is automatic (learned from your
  network or from the networks nearby, set only for the room and put back after); without any country the room opens
  on 2.4 GHz and says why. Optional override: *Wi-Fi > Advanced > Wi-Fi country*. *Search rooms* finds rooms on both
  bands and shows the band. Some consoles only see 2.4 GHz: if the other console cannot find your 5 GHz room, set
  2.4 GHz.
- **Cable:** OTG port of the console that gives power → DC (charging) port of the other. **Never OTG to OTG.** A
  popup with a scared Pixelthe reminds you every time (A = continue, B = back).
- **R36S and RK3326 consoles with a legacy port** (yellow ⚠ badge on the Cable tile): never port to port with another
  such console; see [README > ⚠️ WARNING: R36S USERS](../README.md#r36s-warning).
- **Exit keeping connection** leaves the link up so you can start the game; **Disconnect** ends it.

### 4. Play
- **GBA (gpSP):** *Quick Menu > Core Options > Link Cable Mode > Two local GBAs*, then *Start Link Connection* on
  both consoles, or just press **R2** on both.
  gpSP core 1.1.0+: *Link Cable Mode > Two local GBAs (Wireless Adapter)* on both consoles gives each GBA a
  Wireless Adapter instead of the cable (for games that use the adapter). **R2** (L2 up to gpSP/Gambatte 1.1.x) uses
  the adapter when *Link Cable Mode* is *GBA Wireless Adapter* or *Two local GBAs (Wireless Adapter)*. Different
  methods on the two consoles: notice *"The consoles use different link methods"*.
- **NES, SNES, Neo Geo (installed with *Cores > Install and update cores*):** open the same game (the very same
  ROM file) on both consoles with *PixelTether Link (FCEUmm / Snes9x / FBNeo)* and press **R2** on both (1.0.x link
  cores used L2). They need the stock FCEUmm / Snes9x / FBNeo core installed; the host is Player 1, the guest Player 2;
  when the link ends the guest is back in its own game. Neo Geo needs your own `neogeo.zip` (BIOS) on both consoles.
- **N64, PS1 (cores 1.6.3, Vulkan or OpenGL; installed the same way):** alone, just play. Linked: the same game on both, press **R3** on both. N64 needs
  64-bit consoles, with the same GPU and driver unless both use *Fast*. Details: [VULKAN-CORES.md](VULKAN-CORES.md).
- **GB/GBC (Gambatte):** *Core Options > Game Link Mode > Direct Link Auto* on both, or press **R2** on both.
  Gambatte core 1.1.0+: *Core Options > Infrared (GBC)* on both consoles carries the Game Boy Color infrared port
  over the same connection as the cable (both work together). *Link Cable (PixelTether)* off = infrared only.
  A console with infrared off or an older core: notice *"Infrared is off on the other console"*; the cable
  still works.
- **R2** (**R3** on N64 and PS1; gpSP/Gambatte 1.2.0+, link cores 1.1.0+): not linked → start and wait (the game
  pauses); waiting → cancel; linked → end the link on both. One press is one action. (Update both consoles:
  older cores up to gpSP/Gambatte 1.1.x and link cores 1.0.x still use L2; mixed versions still link, only the button
  differs per console.)
- **L2** (no link only; not on N64 and PS1, where it is a button of the game): fast-forward while held. While a link is starting or active, fast-forward is off and
  RetroArch's own fast-forward hotkey is blocked; it comes back when the link ends.
- Save/load state, cheats, reset and rewind work normally with no link and are off while linked. Opening the menu or pausing ends the
  link on both consoles, and each one keeps playing alone.

### 5. When something goes wrong
- *Settings & status > Diagnostics > Save full report* writes `pixeltether-diag.txt` (anonymised; includes the
  *Port type*). Core logs (off until you turn on the core option *PixelTether: Write Logs*): `<ROM folder>/pixeltether-logs/core-gpsp.log` / `core-gambatte.log` (Gambatte logs why
  the link closed and whether both consoles run the same game). N64 and PS1 also write `PixelTether-<core>-debug.txt` next to the game, and
  `PixelTether-<core>-report.txt` with *Write Speed Report* on.
- Report in the [compatibility thread](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1).
  Known issues: [KNOWN-ISSUES.md](KNOWN-ISSUES.md).

---

## Español

### 1. Qué hace
PixelTether conecta dos portátiles para que los juegos de GB/GBC/GBA usen sus funciones de cable link por un cable
USB-C o por Wi-Fi, y para que dos consolas jueguen juntas al mismo juego de NES, SNES, Neo Geo, N64 o PS1. Tiene la **app PixelTether** (conecta las consolas, instala los cores, diagnóstico) y cores de
enlace. Dos vienen con la app: **gpSP PixelTether** (GBA, *Two local GBAs*) y **Gambatte PixelTether** (GB/GBC, *Direct Link Auto*). Su
mascota, **Pixelthe**, te saluda en la pantalla de Estado de la conexión y te avisa de los cables peligrosos.

### 2. Instalar
- **muOS**: instala `PixelTether-v0.10.27.muxapp` desde *Aplicaciones > Archive Manager*.
- **Firmwares con PortMaster** (ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC, UnofficialOS...): copia `pixeltether.zip`
  a la carpeta `autoinstall` de PortMaster, o descomprímelo en la carpeta de ports. Rutas por firmware:
  [README > Instalación por firmware](../README.md#instalación-por-firmware).
- Después abre **Cores > Instalar / actualizar cores** en la app en las dos consolas. Las copias sobrantes de
  versiones anteriores de PixelTether se borran solas (solo las nuestras, nunca los cores del sistema); *Diagnóstico*
  muestra **Cores instalados: N**.
- Cada core tiene su propia versión (*Configuración y estado*: *"Cores: gpSP 2.3.14 OK / Gambatte 1.4.1 OK"*). *Buscar
  actualización* encuentra también versiones nuevas de los cores y entonces descarga solo esos cores (*"Solo cores:
  ..."*); después se instalan en RetroArch como siempre. Si un core sale marcado con **!**, **Reparar cores** vuelve a
  poner la copia correcta.

### 3. Conectar dos consolas
Elige el mismo método en las dos: **Wi-Fi** (estilo Wi-Fi Direct, sin router), **Cable** (USB-C, menor latencia),
**AP y LAN** (punto de acceso local o la misma Wi-Fi de casa).
- **Wi-Fi:** en una consola **Crear sala** (espera: *"Esperando... soy <nombre>"*), en la otra **Buscar salas** y
  elige **Unirse a <nombre>** (cada sala es un Pixelthe flotando). La sala pregunta *"<nombre> quiere enlazarse.
  ¿Aceptar?"*: A = sí, B = no. B en la sala la cierra.
- **Modo de conexión** (tras cualquier enlace Wi-Fi, no USB): **Normal** (sin cambios), **Optimizado** (por defecto:
  primero los paquetes del juego, sin búsquedas de fondo, ahorro de energía intacto) o **Turbo** (además quita el
  ahorro de energía del Wi-Fi: más batería; pregunta antes). A o B deja el modo marcado; se cambia después en
  *Configuración y estado > Optimización de red*.
- **Wi-Fi** (*Configuración y estado > Wi-Fi*, v0.8.3): Wi-Fi sí/no, la red actual (nombre, IP, señal), *Buscar
  redes* y conectarse (teclado en pantalla para la contraseña: cruceta, A escribe, B borra, X muestra / oculta, Y
  teclas, Start confirma, Select cancela), *Otra red...* para redes ocultas, *Olvidar red*. Se guardan como lo hace el
  firmware; la contraseña nunca va en una línea de comandos ni en un registro. Herramientas no soportadas: *"Usa la
  configuración Wi-Fi de tu sistema"*.
- **Banda Wi-Fi** (*Configuración y estado > Wi-Fi*): 2.4 GHz (por defecto, la más compatible) o 5 GHz (suele tener
  menos interferencias y latencia, menos alcance a través de paredes) para las salas que crea esta consola. Solo sale
  en gris si la radio no puede crear una sala en 5 GHz (*"Tu Wi-Fi no permite crear salas en 5 GHz"*). El país Wi-Fi
  es automático (aprendido de tu red o de las redes cercanas, puesto solo para la sala y quitado después); sin ningún
  país la sala se abre en 2.4 GHz y dice por qué. Ajuste opcional: *Wi-Fi > Avanzado > País Wi-Fi*. *Buscar salas*
  encuentra salas en las dos bandas y muestra la banda. Hay consolas que solo ven 2.4 GHz: si la otra consola no
  encuentra tu sala en 5 GHz, pon 2.4 GHz.
- **Cable:** puerto OTG de la consola que da energía → puerto DC (carga) de la otra. **Nunca OTG con OTG.** Una
  ventana con un Pixelthe asustado lo recuerda cada vez (A = continuar, B = atrás).
- **R36S y consolas RK3326 con puerto heredado** (insignia amarilla ⚠ en el icono Cable): nunca puerto a puerto con
  otra consola igual; ver [README > ⚠️ ADVERTENCIA: USUARIOS DE R36S](../README.md#advertencia-r36s).
- **Salir manteniendo la conexión** deja el enlace activo para abrir el juego; **Desconectar** lo termina.

### 4. Jugar
- **GBA (gpSP):** *Menú rápido > Opciones del core > Link Cable Mode > Two local GBAs* y después *Start Link
  Connection* en las dos consolas, o simplemente pulsa **R2** en las dos.
  Core gpSP 1.1.0+: *Link Cable Mode > Two local GBAs (Wireless Adapter)* en las dos consolas pone a cada GBA un
  adaptador inalámbrico (Wireless Adapter) en lugar del cable (para juegos que usan el adaptador). **R2** (L2 hasta
  gpSP/Gambatte 1.1.x) usa el adaptador si *Link Cable Mode* es *GBA Wireless Adapter* o *Two local GBAs (Wireless
  Adapter)*. Métodos distintos en las dos consolas: aviso *"Las consolas usan métodos de enlace distintos"*.
- **NES, SNES, Neo Geo (se instalan con *Cores > Instalar y actualizar cores*):** abre el mismo juego (la
  misma ROM) en las dos consolas con *PixelTether Link (FCEUmm / Snes9x / FBNeo)* y pulsa **R2** en las dos (los cores
  de enlace 1.0.x usaban L2). Necesitan el core original FCEUmm / Snes9x / FBNeo instalado; el anfitrión es el
  Jugador 1 y el invitado el Jugador 2; al terminar el enlace el invitado vuelve a su propio juego. Neo Geo necesita
  tu propia `neogeo.zip` (BIOS) en las dos.
- **N64, PS1 (cores 1.6.3, Vulkan u OpenGL; se instalan igual):** solo, juega sin más. En enlace: el mismo juego en las dos y pulsa **R3** en las dos. N64
  necesita consolas de 64 bits, con la misma GPU y driver salvo que las dos usen *Fast*. Detalles: [VULKAN-CORES.md](VULKAN-CORES.md) (en inglés).
- **GB/GBC (Gambatte):** *Opciones del core > Game Link Mode > Direct Link Auto* en las dos, o pulsa **R2** en las dos.
  Core Gambatte 1.1.0+: *Opciones del core > Infrarrojo (GBC)* en las dos consolas lleva el puerto de infrarrojos
  de Game Boy Color por la misma conexión que el cable (funcionan a la vez). *Cable de enlace (PixelTether)*
  desactivado = solo infrarrojos. Si la otra consola tiene el infrarrojo apagado o un core anterior: aviso
  *"El infrarrojo está apagado en la otra consola"*; el cable sigue funcionando.
- **R2** (**R3** en N64 y PS1; gpSP/Gambatte 1.2.0+, cores de enlace 1.1.0+): sin enlace → empieza y espera
  (el juego se pausa); esperando → cancela; enlazado → cierra el enlace en las dos. Una pulsación es una acción. (Actualiza
  las dos consolas: los cores anteriores hasta gpSP/Gambatte 1.1.x y cores de
  enlace 1.0.x siguen usando L2; las versiones mezcladas siguen enlazando y solo cambia el botón en cada consola.)
- **L2** (solo sin enlace; no en N64 y PS1, donde es un botón del juego): avance rápido mientras se mantiene pulsado. Mientras el enlace se inicia o está activo, el
  avance rápido queda apagado y el atajo propio de avance rápido de RetroArch queda bloqueado; vuelve al terminar el
  enlace.
- Guardar/cargar estado, trucos, reset y rebobinado funcionan con normalidad sin enlace y están apagados durante el enlace. Abrir el menú o
  pausar termina el enlace en las dos consolas, y cada una sigue jugando sola.

### 5. Si algo falla
- *Configuración y estado > Diagnóstico > Guardar informe completo* escribe `pixeltether-diag.txt` (anonimizado;
  incluye el *Tipo de puerto*). Registros de los cores (desactivados hasta que actives la opción *PixelTether: Write Logs* del core): `<carpeta de ROMs>/pixeltether-logs/core-gpsp.log` /
  `core-gambatte.log` (Gambatte registra por qué se cerró el enlace y si las dos consolas tienen el mismo juego).
  N64 y PS1 escriben además `PixelTether-<core>-debug.txt` junto al juego, y `PixelTether-<core>-report.txt` con *Write Speed Report* activado.
- Informa en el [hilo de compatibilidad](https://github.com/alemoraninstitucional-debug/pixeltether/issues/1).
  Problemas conocidos: [KNOWN-ISSUES.md](KNOWN-ISSUES.md).
