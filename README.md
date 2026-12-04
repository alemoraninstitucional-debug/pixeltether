<p align="center"><img src="assets/banner.svg" alt="PixelTether — Plug &amp; Play &amp; Transfer" width="100%"></p>

<p align="center">
  <img src="assets/link-usbc.svg" alt="USB-C cable link" height="70">
  &nbsp;
  <img src="assets/link-wifi.svg" alt="Wi-Fi link" height="70">
</p>

<p align="center"><b><a href="#english">English</a></b> · <b><a href="#español">Español</a></b></p>

> **Status / Estado: v0.7 pre-release — not yet tested on a real console. / aún sin probar en una consola real.**
> Everything was verified on PC builds, ARM builds under QEMU emulation, loopback networking and simulated firmware.
> Todo se verificó con compilaciones de PC, compilaciones ARM bajo emulación QEMU, red local simulada y firmwares simulados.

---

## English

### What is PixelTether?
Remember linking two handhelds with a link cable to trade, battle or play co-op? **PixelTether brings
that back to modern Linux retro handhelds**: two consoles running RetroArch connect by a
**USB-C ↔ USB-C cable** or by **Wi-Fi** (Wi-Fi Direct, local hotspot or home Wi-Fi), and GB/GBC/GBA
games use their link-cable features as if a real cable joined them.

It has three parts:

| Part | What it does |
|---|---|
| **PixelTether app** (PortMaster / muOS) | A simple menu (English or Spanish) that connects the two consoles, shows latency and signal, installs the link cores and checks RetroArch settings. |
| **gpSP PixelTether core** (GBA) | *Two local GBAs* link mode: each console runs **both** GBAs (yours, plus a hidden copy of your friend's) in perfect sync. Only button presses travel over the connection, so the link is exact and the fast recompiler (DRC) stays on. |
| **Gambatte PixelTether core** (GB/GBC) | *Direct Link Auto*: the classic serial link over an authenticated connection. |

### Designed for handhelds like these
<p>
  <img src="assets/consoles/vertical-dual-stick.svg" alt="Vertical dual-stick" width="180">
  <img src="assets/consoles/clamshell.svg" alt="Clamshell" width="180">
  <img src="assets/consoles/horizontal.svg" alt="Horizontal" width="180">
  <img src="assets/consoles/vertical-compact.svg" alt="Vertical compact" width="180">
</p>

Vertical dual-stick (R36S type) · Clamshell (Miyoo Flip type) · Horizontal (RG35XXH type) · Vertical compact
(RG35XX Plus / RG34XX type). The targets are ARM64 and ARM32 Linux handhelds with RetroArch and glibc ≥ 2.28,
on firmwares such as muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC and others with PortMaster.
**None of these devices has been tested yet** (see [KNOWN-ISSUES](docs/KNOWN-ISSUES.md)). The drawings are generic
silhouettes; device names are only used to describe the shape. PixelTether is not affiliated with any maker.

### Download
Get the files from **[Releases](../../releases)**:

| File | For |
|---|---|
| `pixeltether.zip` | PortMaster (most firmwares) |
| `PixelTether-v0.7-Universal.muxapp` | muOS |
| `PixelTether-v0.7-cores-aarch64.zip` / `-armhf.zip` | the two link cores alone (gpSP + Gambatte), for manual install |
| `SHA256SUMS` | checksums |

No games, BIOS images or RetroArch are included. Use your own legally obtained games.

### The app

<p align="center">
  <img src="docs/screenshots/en_usb.gif" width="400" alt="USB Direct animation">
  <img src="docs/screenshots/en_wifi.gif" width="400" alt="Wi-Fi Direct animation">
</p>
<p align="center">
  <img src="docs/screenshots/en_menu.gif" width="400" alt="Main menu animation">
</p>

*USB Direct: two consoles wait for the cable and join when it is plugged in · Wi-Fi Direct: search, floating
consoles with short names, pairing code, connected · Main menu: long lists keep scrolling.*
These animations are drawn by the app's real interface code (`ui/view.py`) at 640x480 with a **simulated**
connection ([`tools/render_gifs.py`](src/app/pixeltether/tools/render_gifs.py)); they are not recordings of a real console.
The same interface adapts to every screen from 320x240 to 1920x1080, in English or Spanish.

**Controls:** **D-pad** moves · **A** (or START) chooses · **B** goes back (on the main menu: exit) · **SELECT + START** exit prompt.
The bottom bar always shows the buttons that work on the current screen. When a list does not fit, a scroll bar
and blinking arrows appear: keep pressing down.

### How to use it

**1. Install the app on both consoles.**
PortMaster → copy `pixeltether.zip` to PortMaster's autoinstall folder (or install it from PortMaster);
muOS → install the `.muxapp` from Applications → Archive Manager.

**2. Install the link cores (once, on both consoles).**

<img align="right" src="docs/screenshots/en_install_cores.png" width="280" alt="Install cores">

Open **PixelTether** → **Install GBA and GB/GBC cores**. The app copies the gpSP and Gambatte PixelTether cores
next to RetroArch's cores. Alternative, in the same screen: **Replace system cores** finds your system's
gpSP/Gambatte cores on any partition and replaces them, keeping a backup you can bring back at any time with
**Restore system cores**. If they are already ours it says *"Cores already installed."*
<br clear="right">

**3. Connect the two consoles** (same method on both):

| Method | Best for | How |
|---|---|---|
| **USB Direct** (USB-C cable) | lowest latency | **Start USB Direct** on both. The two consoles wait (*"Waiting for connection"*); plug in a USB-C ↔ USB-C **data** cable and they join: *"Connection successful!"* |
| **Wi-Fi Direct** | default, no router | Console 1: **Wait for connection**. Console 2: **Search consoles** → the consoles found float on screen with their short name → choose console 1. Check that **the same 4-digit code** shows on both and choose **Confirm: the codes match** on both. |
| **SoftAP** (local hotspot) | no Wi-Fi Direct | Console 1: **Start SoftAP (host)**. Console 2: **Join the other console's SoftAP**. |
| **LAN** | same home Wi-Fi | **Start LAN connection** on both. |

<p align="center">
  <img src="docs/screenshots/en_wifi_peers.png" width="260" alt="Consoles found">
  <img src="docs/screenshots/en_pairing.png" width="260" alt="Pairing code">
  <img src="docs/screenshots/en_usb_connected.png" width="260" alt="USB Direct connected">
</p>
<p align="center"><i>Consoles found · pairing code · USB Direct connected</i></p>

**4. Check the link (optional).** **Connection status** shows the link type, the other console's name,
latency and signal, and that *Cable Link protection* is on.

**5. Leave the app without cutting the link:** **Exit keeping connection** (last item of the main menu), then
start your game in RetroArch with the PixelTether core.

<p align="center">
  <img src="docs/screenshots/en_status.png" width="300" alt="Connection status">
  <img src="docs/screenshots/en_main_end.png" width="300" alt="Exit keeping connection">
</p>

**6. In the game:** **GBA:** *Quick Menu → Core Options → Link Cable Mode → Two local GBAs*.
**GB/GBC:** *Core Options → Direct Link Auto*. Both players need the game, or the owner can allow sending it
(*Connection status → Allow sending my game to the other console*); the receiving console keeps it only in memory
and discards it when the link ends.

**7. Play!** When you are done, open the RetroArch menu (the link ends on both consoles) or choose **Disconnect** in the app.

Optional: *Core Options → Cable Link Input Buffer* (0–3 frames or *Automatic*). Higher = smoother on a weak
connection, lower = less input delay. Default: 2 (Balanced).

### Rules of use
- Both consoles must run the **same PixelTether version** and the same core.
- The link is private: consoles pair with a code you confirm on both screens; every packet is
  authenticated. A console that does not know the session key is ignored ("Connection not found.").
- **Normal game buttons and in-game saves always work** during the link (the game saves as usual).
- **Nothing that would change only one side is allowed to break the game silently**: instead, the link
  ends cleanly on **both** consoles and each keeps playing alone. It **never reconnects by itself**; to link
  again, select the link mode again.
- In RetroArch keep *Pause content when menu is active* **on** (the app turns it on during the link and restores your setting afterwards).
- While linked, the app also suspends rewind buffer, run-ahead, preemptive frames and auto save/load state for that core, and restores them afterwards.

### When does the link disconnect?
| Situation | What happens |
|---|---|
| **Opening the RetroArch quick menu / main menu** on either console | After 400 ms the link ends on **both** consoles; both games keep running single-player. (Intentional: the menu hotkey is never blocked — it is *the* way to leave the link.) |
| **Save state / load state** | Link ends on both, then the state is saved / loaded. |
| **Fast-forward, rewind, slow motion, frame advance** | Link ends on both, then the function runs. |
| **Cheats** (apply or reset) | Link ends on both, then the cheats apply. |
| **Reset** | Link ends on both, then the game resets. |
| **The other console goes silent for 3 s** (out of range, cable pulled, powered off, crashed) | Link ends: *"Cable Link disconnected. Normal controls restored."* |
| **Missing inputs for 2.5 s** while the other console is still connected (e.g. it paused) | Link ends on both. |
| **The two copies of a game diverge** (state check fails) | Link ends on both instead of continuing out of sync. |
| **Pressing Disconnect** in the app | Link and network connection end; network settings are restored. |
| **Not enough memory** for the second GBA, other console incompatible, game not available | The link does not start (a message explains why); the game keeps running alone. |
| Search finds no console in 10 s / setup does not finish in 30 s | *"Connection not found."* / *"Cable Link could not start."* |

Messages appear in English or Spanish, following RetroArch's language.
Changes to options that affect emulation (recompiler, sprite limit, buffer) wait until the link ends.
With RetroArch's own *conventional* netplay cable (not a PixelTether link), save/load state, cheats and reset
are refused instead, because the core cannot close that connection.

### How it was built
- **Starting point:** the open-source libretro cores [gpSP](https://github.com/libretro/gpsp) and
  [Gambatte](https://github.com/libretro/gambatte-libretro) (GPL-2.0). Every change is kept as a patch
  series in [`patches/`](patches) on top of the upstream snapshot.
- **gpSP link:** a second, hidden copy of the core is loaded with `dlmopen` in its own linker namespace,
  wired to the visible one by a deterministic in-process serial link. Over the network only inputs and
  periodic state hashes are exchanged (UDP with TCP fallback), with an input buffer to hide latency.
  Between sessions the hidden copy is "parked" instead of unloaded, so memory stays flat across
  reconnects (100 cycles measured: [BENCHMARK-MEMORY](docs/BENCHMARK-MEMORY.md)).
- **Security:** protocol v2 — session id + HMAC-SHA256 tag on every packet, size limits, peer address
  filtering; the session key lives only in a private file (mode 0600). Fuzzed with ~1,400–1,900 forged packets per run.
- **App:** Python 3 (standard library only) + SDL2 through ctypes; a small privileged broker with a
  closed list of operations (it never runs commands received from the network).
- **Toolchain:** ARM builds are compiled in a Debian 10 chroot (glibc 2.28, GCC 8.3) so they load on
  older firmwares; the packager refuses any core needing a newer glibc.
- **Testing:** harnesses that run two consoles (four GBAs) on one PC with real sockets, on x86_64 and
  under QEMU for arm64/armhf; fake firmware trees and fake network tools for the app (≈480 tests).
- **AI-assisted:** designed and developed with Claude (Anthropic) via Claude Code, with every result
  recorded at its real evidence level ([ESTADO-REAL](ESTADO-REAL.md)).
- **Art:** generated by [`tools/make_art.py`](tools/make_art.py); the app draws its pixel-art consoles, icons and
  animations itself ([`ui/art.py`](src/app/pixeltether/ui/art.py), [`ui/scenes.py`](src/app/pixeltether/ui/scenes.py)); pixel text uses Terminus Font (OFL 1.1).

### Build from source
```bash
bash scripts/setup_buster_toolchain.sh   # once (root, Linux/WSL)
bash scripts/build_all.sh
bash scripts/test_all.sh                 # "quick" skips the long gpSP battery
bash scripts/package_all.sh
```
Details: [docs/BUILD.md](docs/BUILD.md) · Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
Protocol: [docs/PROTOCOL.md](docs/PROTOCOL.md) · Changes: [CHANGELOG.md](CHANGELOG.md).

### License
gpSP and Gambatte and the PixelTether changes to them: GPL-2.0. App and tools: GPL-2.0-or-later.
UI and art font: Terminus Font, SIL OFL 1.1. Full texts in [`licenses/`](licenses).
Game console and format names are used only to say which games the cores accept.

---

## Español

### ¿Qué es PixelTether?
¿Recuerdas conectar dos portátiles con un cable link para intercambiar, combatir o jugar en cooperativo?
**PixelTether trae eso a las portátiles retro con Linux**: dos consolas con RetroArch se conectan con un
**cable USB-C ↔ USB-C** o por **Wi-Fi** (Wi-Fi Direct, punto de acceso local o la Wi-Fi de casa), y los juegos
de GB/GBC/GBA usan sus funciones de cable link como si un cable real las uniera.

Tiene tres partes:

| Parte | Qué hace |
|---|---|
| **App PixelTether** (PortMaster / muOS) | Un menú sencillo (inglés o español) que conecta las dos consolas, muestra latencia y señal, instala los cores de enlace y revisa los ajustes de RetroArch. |
| **Core gpSP PixelTether** (GBA) | Modo *Two local GBAs*: cada consola ejecuta **las dos** GBA (la tuya y una copia oculta de la de tu amigo) perfectamente sincronizadas. Por la conexión solo viajan los botones, así que el enlace es exacto y el recompilador rápido (DRC) sigue activo. |
| **Core Gambatte PixelTether** (GB/GBC) | *Direct Link Auto*: el enlace serie clásico sobre una conexión autenticada. |

### Pensado para portátiles como estas
<p>
  <img src="assets/consoles/vertical-dual-stick.svg" alt="Vertical con dos sticks" width="180">
  <img src="assets/consoles/clamshell.svg" alt="Concha" width="180">
  <img src="assets/consoles/horizontal.svg" alt="Horizontal" width="180">
  <img src="assets/consoles/vertical-compact.svg" alt="Vertical compacta" width="180">
</p>

Vertical con dos sticks (tipo R36S) · Concha (tipo Miyoo Flip) · Horizontal (tipo RG35XXH) · Vertical compacta
(tipo RG35XX Plus / RG34XX). El objetivo son portátiles Linux ARM64 y ARM32 con RetroArch y glibc ≥ 2.28, con
firmwares como muOS, ArkOS, dArkOS, ROCKNIX, Knulli, AmberELEC y otros con PortMaster.
**Ninguno de estos dispositivos se ha probado todavía** (ver [KNOWN-ISSUES](docs/KNOWN-ISSUES.md)). Los dibujos son
siluetas genéricas; los nombres de dispositivos solo describen la forma. PixelTether no está afiliado a ningún fabricante.

### Descarga
Los archivos están en **[Releases](../../releases)**:

| Archivo | Para |
|---|---|
| `pixeltether.zip` | PortMaster (la mayoría de firmwares) |
| `PixelTether-v0.7-Universal.muxapp` | muOS |
| `PixelTether-v0.7-cores-aarch64.zip` / `-armhf.zip` | solo los dos cores de enlace (gpSP + Gambatte), para instalar a mano |
| `SHA256SUMS` | sumas de verificación |

No incluye juegos, BIOS ni RetroArch. Usa tus propios juegos obtenidos legalmente.

### La app

<p align="center">
  <img src="docs/screenshots/es_usb.gif" width="400" alt="Animación USB Direct">
  <img src="docs/screenshots/es_wifi.gif" width="400" alt="Animación Wi-Fi Direct">
</p>
<p align="center">
  <img src="docs/screenshots/es_menu.gif" width="400" alt="Animación del menú principal">
</p>

*USB Direct: dos consolas esperan el cable y se unen al conectarlo · Wi-Fi Direct: búsqueda, consolas flotando
con nombre corto, código de emparejamiento, conectado · Menú principal: las listas largas siguen bajando.*
Estas animaciones las dibuja el código real de la interfaz (`ui/view.py`) a 640x480 con una conexión **simulada**
([`tools/render_gifs.py`](src/app/pixeltether/tools/render_gifs.py)); no son grabaciones de una consola real.
La misma interfaz se adapta a cualquier pantalla de 320x240 a 1920x1080, en español o inglés.

**Controles:** **cruceta** mueve · **A** (o START) elige · **B** vuelve atrás (en el menú principal: salir) · **SELECT + START** pregunta si salir.
La barra de abajo siempre muestra los botones que funcionan en esa pantalla. Si una lista no cabe, aparecen una
barra de desplazamiento y flechas que parpadean: sigue bajando.

### Cómo se usa

**1. Instala la app en las dos consolas.**
PortMaster → copia `pixeltether.zip` a la carpeta de autoinstalación de PortMaster (o instálalo desde PortMaster);
muOS → instala el `.muxapp` desde Aplicaciones → Archive Manager.

**2. Instala los cores de enlace (una vez, en las dos consolas).**

<img align="right" src="docs/screenshots/es_install_cores.png" width="280" alt="Instalar cores">

Abre **PixelTether** → **Instalar cores de GBA y GBC/GB**. La app copia los cores gpSP y Gambatte PixelTether junto
a los cores de RetroArch. Alternativa, en la misma pantalla: **Reemplazar cores del sistema** busca los cores
gpSP/Gambatte del sistema en cualquier partición y los reemplaza, guardando una copia que puedes devolver cuando
quieras con **Restaurar cores del sistema**. Si ya son los nuestros responde *"Cores ya instalados."*
<br clear="right">

**3. Conecta las dos consolas** (el mismo método en las dos):

| Método | Mejor para | Cómo |
|---|---|---|
| **USB Direct** (cable USB-C) | menor latencia | **Iniciar USB Direct** en las dos. Las consolas esperan (*"Esperando conexión"*); conecta un cable USB-C ↔ USB-C **de datos** y se unen: *"¡Conexión exitosa!"* |
| **Wi-Fi Direct** | por defecto, sin router | Consola 1: **Esperar conexión**. Consola 2: **Buscar consolas** → las consolas encontradas aparecen flotando con su nombre corto → elige la consola 1. Comprueba que se vea **el mismo código de 4 dígitos** en las dos y elige **Confirmar: los códigos coinciden** en las dos. |
| **SoftAP** (punto de acceso local) | sin Wi-Fi Direct | Consola 1: **Iniciar SoftAP (anfitrión)**. Consola 2: **Unirse al SoftAP de la otra consola**. |
| **LAN** | misma Wi-Fi de casa | **Iniciar conexión LAN** en las dos. |

<p align="center">
  <img src="docs/screenshots/es_wifi_peers.png" width="260" alt="Consolas encontradas">
  <img src="docs/screenshots/es_pairing.png" width="260" alt="Código de emparejamiento">
  <img src="docs/screenshots/es_usb_connected.png" width="260" alt="USB Direct conectado">
</p>
<p align="center"><i>Consolas encontradas · código de emparejamiento · USB Direct conectado</i></p>

**4. Revisa el enlace (opcional).** **Estado de la conexión** muestra el tipo de enlace, el nombre de la otra
consola, la latencia y la señal, y que la *Protección Cable Link* está activada.

**5. Sal de la app sin cortar el enlace:** **Salir manteniendo la conexión** (última opción del menú principal) y
abre tu juego en RetroArch con el core PixelTether.

<p align="center">
  <img src="docs/screenshots/es_status.png" width="300" alt="Estado de la conexión">
  <img src="docs/screenshots/es_main_end.png" width="300" alt="Salir manteniendo la conexión">
</p>

**6. En el juego:** **GBA:** *Quick Menu → Opciones del core → Link Cable Mode → Two local GBAs*.
**GB/GBC:** *Opciones del core → Direct Link Auto*. Los dos jugadores necesitan el juego, o el dueño puede permitir
enviarlo (*Estado de la conexión → Permitir enviar mi juego a la otra consola*); la consola que lo recibe lo guarda
solo en memoria y lo descarta al terminar el enlace.

**7. ¡A jugar!** Para terminar, abre el menú de RetroArch (el enlace termina en las dos consolas) o elige **Desconectar** en la app.

Opcional: *Opciones del core → Cable Link Input Buffer* (0–3 frames o *Automatic*). Más alto = más fluido con
mala conexión; más bajo = menos retardo. Por defecto: 2 (Equilibrado).

### Reglas de uso
- Las dos consolas deben tener **la misma versión de PixelTether** y el mismo core.
- El enlace es privado: las consolas se emparejan con un código que confirmas en las dos pantallas y cada paquete
  va autenticado. Una consola que no conoce la clave de la sesión se ignora ("Conexión no encontrada.").
- **Los botones normales del juego y el guardado dentro del juego funcionan siempre** durante el enlace.
- **Nada que cambie solo un lado puede romper la partida en silencio**: en su lugar, el enlace se cierra limpiamente en
  **las dos** consolas y cada una sigue jugando sola. **Nunca se reconecta solo**; para enlazar otra vez, vuelve a elegir el modo de enlace.
- En RetroArch deja **activado** *Pausar contenido con el menú activo* (la app lo activa durante el enlace y luego restaura tu ajuste).
- Durante el enlace la app también suspende el búfer de rebobinado, run-ahead, frames preventivos y el guardado/carga automática de estado de ese core, y los restaura al terminar.

### ¿Cuándo se desconecta el enlace?
| Situación | Qué pasa |
|---|---|
| **Abrir el Quick Menu / menú de RetroArch** en cualquiera de las dos | A los 400 ms el enlace termina en **las dos** consolas; ambos juegos siguen en un jugador. (Intencional: el atajo del menú nunca se bloquea; es *la* forma de salir del enlace.) |
| **Guardar / cargar estado** | El enlace termina en las dos y luego se guarda / carga el estado. |
| **Avance rápido, rebobinar, cámara lenta, avance por frame** | El enlace termina en las dos y luego se ejecuta la función. |
| **Trucos** (aplicar o quitar) | El enlace termina en las dos y luego se aplican. |
| **Reset** | El enlace termina en las dos y luego se reinicia el juego. |
| **La otra consola deja de responder 3 s** (fuera de alcance, cable desconectado, apagada, colgada) | Termina el enlace: *"Cable Link desconectado. Funciones normales restauradas."* |
| **Faltan entradas durante 2,5 s** con la otra consola aún conectada (p. ej. se pausó) | Termina el enlace en las dos. |
| **Las dos copias del juego divergen** (falla la comprobación de estado) | Termina el enlace en las dos en vez de seguir desincronizado. |
| **Pulsar Desconectar** en la app | Terminan el enlace y la conexión de red; se restauran tus ajustes de red. |
| **Memoria insuficiente** para la segunda GBA, consola incompatible, juego no disponible | El enlace no empieza (un mensaje explica por qué); el juego sigue solo. |
| La búsqueda no encuentra consola en 10 s / la preparación no termina en 30 s | *"Conexión no encontrada."* / *"No se pudo iniciar Cable Link."* |

Los mensajes salen en inglés o español según el idioma de RetroArch.
Los cambios de opciones que afectan a la emulación (recompilador, límite de sprites, búfer) esperan a que termine el enlace.
Con el cable *convencional* de netplay de RetroArch (no un enlace PixelTether), guardar/cargar estado, trucos y reset se
rechazan, porque el core no puede cerrar esa conexión.

### Cómo se hizo
- **Punto de partida:** los cores libretro de código abierto [gpSP](https://github.com/libretro/gpsp) y
  [Gambatte](https://github.com/libretro/gambatte-libretro) (GPL-2.0). Cada cambio está en una serie de parches en
  [`patches/`](patches) sobre la copia original.
- **Enlace gpSP:** una segunda copia oculta del core se carga con `dlmopen` en su propio espacio de enlazado y se une
  a la visible con un enlace serie determinista dentro del proceso. Por la red solo viajan las entradas y hashes
  periódicos del estado (UDP con respaldo TCP), con un búfer de entrada que oculta la latencia. Entre sesiones la copia
  oculta se "aparca" en vez de descargarse, así la memoria se mantiene estable al reconectar (100 ciclos medidos:
  [BENCHMARK-MEMORY](docs/BENCHMARK-MEMORY.md)).
- **Seguridad:** protocolo v2 — id de sesión + etiqueta HMAC-SHA256 en cada paquete, límites de tamaño, filtro de la
  dirección del otro equipo; la clave solo vive en un archivo privado (modo 0600). Probado con ~1.400–1.900 paquetes falsos por prueba.
- **App:** Python 3 (solo biblioteca estándar) + SDL2 por ctypes; un pequeño intermediario con privilegios y una lista
  cerrada de operaciones (nunca ejecuta órdenes recibidas por la red).
- **Compilación:** los binarios ARM se compilan en un chroot de Debian 10 (glibc 2.28, GCC 8.3) para que carguen en
  firmwares antiguos; el empaquetador rechaza cualquier core que pida una glibc más nueva.
- **Pruebas:** arneses que ejecutan dos consolas (cuatro GBA) en un PC con sockets reales, en x86_64 y bajo QEMU para
  arm64/armhf; firmwares y herramientas de red simuladas para la app (≈480 pruebas).
- **Con ayuda de IA:** diseñado y desarrollado con Claude (Anthropic) mediante Claude Code, registrando cada resultado
  con su nivel real de evidencia ([ESTADO-REAL](ESTADO-REAL.md)).
- **Arte:** generado por [`tools/make_art.py`](tools/make_art.py); la app dibuja ella misma sus consolas pixel art, iconos y
  animaciones ([`ui/art.py`](src/app/pixeltether/ui/art.py), [`ui/scenes.py`](src/app/pixeltether/ui/scenes.py)); el texto pixelado usa Terminus Font (OFL 1.1).

### Compilar desde el código
```bash
bash scripts/setup_buster_toolchain.sh   # una vez (root, Linux/WSL)
bash scripts/build_all.sh
bash scripts/test_all.sh                 # "quick" omite la batería larga de gpSP
bash scripts/package_all.sh
```
Detalles: [docs/BUILD.md](docs/BUILD.md) · Arquitectura: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
Protocolo: [docs/PROTOCOL.md](docs/PROTOCOL.md) · Cambios: [CHANGELOG.md](CHANGELOG.md).

### Licencia
gpSP, Gambatte y los cambios de PixelTether sobre ellos: GPL-2.0. App y herramientas: GPL-2.0 o posterior.
Fuente de la interfaz y del arte: Terminus Font, SIL OFL 1.1. Textos completos en [`licenses/`](licenses).
Los nombres de consolas y formatos se usan solo para indicar qué juegos aceptan los cores.
