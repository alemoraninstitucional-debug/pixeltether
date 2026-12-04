# PixelTether v0.6 — Manual

**Plug & Play & Transfer** · For GB/GBC/GBA games · English first, [Español abajo](#español)

> Status: pre-release. Built and tested on PC and under emulation only; not yet run on a real
> handheld (see ESTADO-REAL.md). PixelTether does not include games or BIOS files.

---

## English

### 1. What it does
PixelTether connects two handhelds so GB/GBC/GBA games can use their link cable features
wirelessly or over USB. It has two parts:
- **The PixelTether app**: sets up the connection between the consoles.
- **Two link-enabled cores**: the GBA core (Link Cable Mode) and the GB/GBC core (Direct Link Auto).

### 2. Install
- **PortMaster** (most firmwares): copy `pixeltether.zip` (or `gameboylink.zip`, the same file)
  into PortMaster's autoinstall folder, or install it from PortMaster. Then open *PixelTether* from Ports.
- **muOS**: copy `PixelTether-v0.6-Universal.muxapp` to the console and install it from
  Applications → Archive Manager.
- Then open **Install / Manage Cores** in the app to install the link cores (see 5).

### 3. Connect two consoles
Open PixelTether on **both** consoles and choose the same method on both.

| Method | When to use | Steps |
|---|---|---|
| **Wi-Fi Direct** | Best default; no router needed | Console 1: *Wait for connection*. Console 2: *Search consoles* → pick Console 1. |
| **USB Connection** | Lowest latency; USB-C cable between consoles | Connect the cable, choose *Start USB connection* on both. |
| **Local Hotspot** | Wi-Fi Direct not supported | Console 1: *Start hotspot (host)* — it shows a network name and password. Console 2: *Join the other console's hotspot*. |
| **LAN Connection** | Both on the same home Wi-Fi | *Start LAN connection* on both. |

When connected, **Connection Status** shows the other console, latency, jitter and packet loss,
and can run a diagnostic. **Exit** leaves the connection active so you can start your game;
**Disconnect** ends it and restores your network settings.

### 4. Play
- **GBA**: in RetroArch, open *Quick Menu → Core Options → Link Cable Mode*:
  - *Disabled*: no link.
  - *Automatic*: link cable detected automatically.
  - *Two local GBAs*: two-player games across both consoles. Each console runs both GBAs
    in sync; only button presses travel over the network. Both players need the same game
    file, or the owner can allow sending it (see below).
- **GB/GBC**: *Core Options → Direct Link Auto*.
- **Sharing your game**: *Connection Status → Allow sending my game to the other console*.
  It is off by default and turns off again on disconnect. The receiving console keeps the
  game only in memory: nothing is written to its storage, and it is discarded when the link ends.
- **Opening the RetroArch menu ends the link on both consoles**; both games keep running
  single-player. To link again, select *Two local GBAs* again. It never reconnects silently.
  - For this to work, RetroArch's *Pause content when menu is active* must be on. The app
    warns you if it is off.

### 5. Install / Manage Cores
- **Install**: copies the core into the firmware's own cores folder. Cores are only installed
  on the firmware's own storage.
- **Set as default**: makes the link core the default for that system, after backing up the
  current default.
- **Restore previous default**: puts the backed-up default core back.
- **Uninstall**: removes only files PixelTether installed.
- **Firmware support**:
  - muOS: full support.
  - ArkOS / dArkOS: install, plus the RetroArch playlist default.
  - ROCKNIX, Knulli, AmberELEC, UnofficialOS: system cores are read-only, so the app explains
    this and changes nothing.

### 6. Language
*Language* switches between English and Español. The choice is remembered after closing the app.

### 7. Troubleshooting
| Message | What to do |
|---|---|
| Wi-Fi Direct is not supported… | Use Local Hotspot, LAN or USB. |
| This console cannot create a Wi-Fi hotspot. | Use the other console as host, or LAN/USB. |
| The other console stopped responding. | Check distance/cable; connect again from the app. |
| Low memory… | Close other apps; the link needs memory for the second GBA. |
| RetroArch keeps games running in its menu… | Turn on *Pause content when menu is active*. |

---

## Español

### 1. Qué hace
PixelTether conecta dos consolas portátiles para que los juegos GB/GBC/GBA usen sus funciones
de cable link sin cables o por USB. Tiene dos partes:
- **La app PixelTether**: prepara la conexión entre las consolas.
- **Dos núcleos con enlace**: el de GBA (Link Cable Mode) y el de GB/GBC (Direct Link Auto).

### 2. Instalación
- **PortMaster** (la mayoría de firmwares): copia `pixeltether.zip` (o `gameboylink.zip`, es el
  mismo archivo) en la carpeta de autoinstalación de PortMaster, o instálalo desde PortMaster.
  Después abre *PixelTether* desde Ports.
- **muOS**: copia `PixelTether-v0.6-Universal.muxapp` a la consola e instálalo desde
  Applications → Archive Manager.
- Después abre **Instalar / Gestionar núcleos** en la app para instalar los núcleos (ver 5).

### 3. Conectar dos consolas
Abre PixelTether en **las dos** consolas y elige el mismo método en ambas.

| Método | Cuándo usarlo | Pasos |
|---|---|---|
| **Wi-Fi Direct** | Opción recomendada; sin router | Consola 1: *Esperar conexión*. Consola 2: *Buscar consolas* → elige la Consola 1. |
| **Conexión USB** | Menor latencia; cable USB-C entre consolas | Conecta el cable y elige *Iniciar conexión USB* en las dos. |
| **Punto de acceso local** | Si no hay Wi-Fi Direct | Consola 1: *Crear punto de acceso (anfitrión)*; muestra nombre de red y contraseña. Consola 2: *Unirse al punto de acceso de la otra consola*. |
| **Conexión LAN** | Ambas en el mismo Wi-Fi de casa | *Iniciar conexión LAN* en las dos. |

Una vez conectadas, **Estado de la conexión** muestra la otra consola, la latencia, el jitter
y la pérdida de paquetes, y permite ejecutar un diagnóstico. **Salir** mantiene la conexión
activa para que abras tu juego; **Desconectar** la termina y restaura la red.

### 4. Jugar
- **GBA**: en RetroArch, *Menú rápido → Opciones del núcleo → Link Cable Mode*:
  - *Disabled*: sin enlace.
  - *Automatic*: el cable link se detecta solo.
  - *Two local GBAs*: juegos de dos jugadores entre las dos consolas. Cada consola ejecuta
    las dos GBA sincronizadas; por la red solo viajan los botones. Ambos necesitan el mismo
    archivo de juego, o su dueño puede permitir enviarlo (ver abajo).
- **GB/GBC**: *Opciones del núcleo → Direct Link Auto*.
- **Compartir tu juego**: *Estado de la conexión → Permitir enviar mi juego a la otra consola*.
  Está desactivado por defecto y se desactiva al desconectar. La consola que lo recibe lo guarda
  solo en memoria: no se escribe nada en su almacenamiento y se descarta al terminar el enlace.
- **Abrir el menú de RetroArch termina el enlace en las dos consolas**; los dos juegos siguen
  en modo un jugador. Para volver a enlazar, elige otra vez *Two local GBAs*. Nunca se
  reconecta solo.
  - Para que funcione, la opción *Pausar contenido al activar el menú* de RetroArch debe
    estar activada. La app avisa si está desactivada.

### 5. Instalar / Gestionar núcleos
- **Instalar**: copia el núcleo en la carpeta de núcleos del propio firmware. Solo se instala
  en el almacenamiento del firmware.
- **Usar como predeterminado**: lo pone como núcleo por defecto del sistema, después de guardar
  una copia del actual.
- **Restaurar predeterminado anterior**: vuelve a poner el núcleo guardado.
- **Desinstalar**: borra solo los archivos que instaló PixelTether.
- **Firmwares compatibles**:
  - muOS: compatibilidad completa.
  - ArkOS / dArkOS: instalación y predeterminado en la lista de RetroArch.
  - ROCKNIX, Knulli, AmberELEC, UnofficialOS: sus núcleos son de solo lectura, así que la app
    lo explica y no cambia nada.

### 6. Idioma
*Idioma* cambia entre English y Español. La elección se recuerda al cerrar la app.

### 7. Solución de problemas
| Mensaje | Qué hacer |
|---|---|
| Wi-Fi Direct no es compatible… | Usa Punto de acceso local, LAN o USB. |
| Esta consola no puede crear un punto de acceso Wi-Fi. | Usa la otra consola como anfitrión, o LAN/USB. |
| La otra consola dejó de responder. | Revisa distancia o cable; vuelve a conectar desde la app. |
| Memoria baja… | Cierra otras apps; el enlace necesita memoria para la segunda GBA. |
| RetroArch sigue ejecutando el juego en su menú… | Activa *Pausar contenido al activar el menú*. |
