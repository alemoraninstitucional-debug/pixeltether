**PixelTether v0.8: pre-release, AI-generated, being tested on real consoles. / Pre-release, generado con IA, en pruebas en consolas reales.**

## English

PixelTether links two retro handhelds to play GBA / GB / GBC link-cable games, over Wi-Fi or a USB-C cable.
v0.8 adds a safer Cable flow, permissions that work like the firmware's own Wi-Fi app, a "fake Wi-Fi Direct" for consoles
without P2P, a new grid menu, and compatibility with muOS Device Link.

### Downloads

| File | What it is for |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Already includes both cores. |
| `PixelTether-v0.8.muxapp` | muOS app. Already includes both cores. |
| `PixelTether-v0.8-gpSP-core.zip` | gpSP link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8-Gambatte-core.zip` | Gambatte link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8-Source.zip` | source code snapshot |

You only need ONE app per console. The core zips are for manual installs.

### What's new
- gpSP link: fixed "divergence: gba N frame 60" between different consoles (the save memory and the sound resampler position were missing from the shared state; options are now announced as they really run). Checked on PC and under QEMU, not yet on the two real consoles.
- **Updates from the app**: *Status & diagnostics > Check for update*, and a quiet 5 s check at start when there is already internet. A happy little console jumps above *New version X.Y.Z available. Update?*; the update is verified, keeps your settings and logs, keeps the previous version in `.bak`, rolls back on any error and restarts the app. This is the last time v0.8.0 is republished: from now on every change is a new version (0.8.1, 0.8.2...).
- gpSP link start over slow cable paths (USB relay): the state swap keeps reading while it sends, so it no longer times out.
- gpSP: **R2** is the link button: R2 starts the link connection and waits, R2 again cancels the wait or ends the link cleanly on both consoles. R2 is never passed to the game (no fast-forward on R2).
- Core logs next to the game: `<ROM folder>/pixeltether-logs/core-gpsp.log` / `core-gambatte.log` (session identity, both consoles' options, save memory checksum). On a divergence gpSP also writes `pixeltether-logs/divergence/`; compare two consoles with `tools/pt_divdiff.py`. Please attach them from both consoles to reports.
- Cable: one option, **USB cable**. Connect a USB-C cable from the OTG port of one console to the charging/DC port of the other (two-port consoles such as RG353V / RG35XX-H); if both consoles have a single port, use an OTG adapter on one of them. No role questions: the screen shows "Waiting for the other console…", then "Giving power" or "Receiving power", and relinks on hot-plug. A plain muOS Device Link (PixelTether not running on the muOS console) is recognised and linked without pairing.
- Cores find the link through linkd's socket (fixes "No link yet" on dArkOS) and say why when there is none; always-on core logs in Diagnostics.
- Wi-Fi: "fake Wi-Fi Direct" (access point + join) when P2P is missing; fixed IPs 192.168.77.1 / .2.
- Permissions: root, PortMaster `$ESUDO` or `sudo -n`; exFAT/vfat fix for RG353V / dArkOS.
- muOS Device Link: native on muOS, independent clean-room implementation elsewhere (in testing); two muOS consoles only need the cable plus the cores.
- Cores installed per firmware; new grid menu; Y toggles the language; fun console names; real log (`pixeltether.log`).

- Wi-Fi: open it on both consoles, pick "Found: <name>", the other console answers "wants to link. Accept?". B or Start+Select ends an attempt at once; leaving restores the Wi-Fi exactly as it was at launch; Wi-Fi and tethering switches in Status & diagnostics.

- B on the Cable / Wi-Fi screen and Start+Select end the link or attempt at once, with no question.
- Cores: an older PixelTether build is updated instead of refused; "Replace stock cores" asks once for all folders.

### How to test muOS Device Link
On muOS, on BOTH consoles: **Configuration > Connectivity > Direct Link > "USB Cable"** = On. Install the PixelTether cores
(PixelTether > Cores), connect a USB-C data cable, wait for the link to pair, then open the game on both.
Never connect two ports that are both giving power. If it fails, send `pixeltether.log`.

### Tester request: R36S OTG power
With a USB-C power meter, please check whether the OTG port gives 5 V:
1. before opening Cable,
2. after opening Cable,
3. after pressing Give power.

Then share the output of `cat /sys/class/regulator/*/name /sys/class/regulator/*/state` and a photo of the app's
Status & diagnostics screen.

---

## Español

PixelTether une dos portátiles retro para jugar con cable link de GBA / GB / GBC, por Wi-Fi o por cable USB-C.
La v0.8 trae un flujo de Cable más seguro, permisos que funcionan como la app Wi-Fi del propio firmware, un "falso Wi-Fi Direct"
para consolas sin P2P, un menú nuevo en cuadrícula y compatibilidad con muOS Device Link.

### Descargas

| Archivo | Para qué sirve |
|---|---|
| `pixeltether.zip` | app para PortMaster (la mayoría de firmwares). Ya incluye los dos cores. |
| `PixelTether-v0.8.muxapp` | app para muOS. Ya incluye los dos cores. |
| `PixelTether-v0.8-gpSP-core.zip` | solo el core de enlace gpSP (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8-Gambatte-core.zip` | solo el core de enlace Gambatte (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8-Source.zip` | copia del código fuente |

Solo necesitas UNA app por consola. Los zips de cores son para instalar a mano.

### Novedades
- Enlace gpSP: arreglada la "divergence: gba N frame 60" entre consolas distintas (faltaban la memoria de guardado y la posición del remuestreador de sonido en el estado compartido; las opciones se anuncian ahora como se ejecutan de verdad). Comprobado en PC y bajo QEMU, aún no en las dos consolas reales.
- **Actualizaciones desde la app**: *Diagnóstico y estado > Buscar actualización*, y una comprobación silenciosa de 5 s al arrancar si ya hay internet. Una consolita salta contenta encima de *Nueva versión X.Y.Z disponible. ¿Actualizar?*; la actualización se verifica, conserva tus ajustes y registros, guarda la versión anterior en `.bak`, vuelve atrás ante cualquier error y reinicia la app. Es la última vez que se republica la v0.8.0: a partir de ahora cada cambio es una versión nueva (0.8.1, 0.8.2...).
- Inicio del enlace gpSP por cables lentos (relé USB): el intercambio de estado sigue leyendo mientras envía, así que ya no agota el tiempo.
- gpSP: **R2** es el botón del enlace: R2 inicia la conexión y espera; R2 otra vez cancela la espera o cierra el enlace limpiamente en las dos consolas. R2 nunca llega al juego (R2 ya no hace avance rápido).
- Registros de los cores junto al juego: `<carpeta de ROMs>/pixeltether-logs/core-gpsp.log` / `core-gambatte.log` (identidad de la sesión, opciones de las dos consolas, suma de control de la memoria de guardado). Si hay divergencia, gpSP escribe además `pixeltether-logs/divergence/`; compara dos consolas con `tools/pt_divdiff.py`. Adjúntalos de las dos consolas a los informes.
- Cable: una sola opción, **Cable USB**. Conecta un cable USB-C desde el puerto OTG de una consola al puerto de carga/DC de la otra (consolas de dos puertos como RG353V / RG35XX-H); si las dos tienen un solo puerto, usa un adaptador OTG en una de ellas. Sin preguntas de papeles: la pantalla muestra "Esperando a la otra consola…", luego "Dando energía" o "Recibiendo energía", y reconecta al enchufar. Un Device Link normal de muOS (sin PixelTether abierto en la consola muOS) se reconoce y enlaza sin emparejar.
- Los cores encuentran el enlace por el socket de linkd (arregla "Aún no hay enlace" en dArkOS) y dicen por qué cuando no lo hay; registros de los cores siempre activos en el diagnóstico.
- Wi-Fi: "falso Wi-Fi Direct" (punto de acceso + unirse) cuando falta P2P; IPs fijas 192.168.77.1 / .2.
- Permisos: root, `$ESUDO` de PortMaster o `sudo -n`; arreglo exFAT/vfat para RG353V / dArkOS.
- muOS Device Link: nativo en muOS, implementación independiente (clean-room) en el resto (en pruebas); dos muOS solo necesitan el cable y los cores.
- Cores instalados según el firmware; menú nuevo en cuadrícula; Y cambia el idioma; nombres de consola divertidos; registro real (`pixeltether.log`).

- Wi-Fi: ábrelo en las dos consolas, elige "Encontrada: <nombre>" y la otra consola responde "quiere enlazar. ¿Aceptar?". B o Start+Select terminan un intento en el acto; al salir el Wi-Fi vuelve exactamente a como estaba al abrir la app; interruptores de Wi-Fi y anclaje en Diagnóstico y estado.

- B en la pantalla de Cable / Wi-Fi y Start+Select terminan el enlace o el intento en el acto, sin preguntar.
- Cores: una versión anterior de PixelTether se actualiza en vez de rechazarse; "Reemplazar cores originales" pregunta una sola vez por todas las carpetas.

### Cómo probar muOS Device Link
En muOS, en las DOS consolas: **Configuración > Conectividad > Direct Link > "USB Cable"** = Activado. Instala los cores de PixelTether
(PixelTether > Cores), conecta un cable USB-C de datos, espera a que el enlace se empareje y abre el juego en las dos.
Nunca conectes dos puertos que estén dando energía. Si falla, envía `pixeltether.log`.

### Petición a testers: energía OTG de la R36S
Con un medidor de potencia USB-C, comprueba si el puerto OTG da 5 V:
1. antes de abrir Cable,
2. después de abrir Cable,
3. después de pulsar Dar energía.

Comparte además la salida de `cat /sys/class/regulator/*/name /sys/class/regulator/*/state` y una foto de la pantalla
Estado y diagnóstico de la app.

## Field fixes / Arreglos de campo
- Miyoo Flip (Knulli): USB networking now works where configfs was not mounted; generic OTG detection for all consoles. / USB ya funciona donde configfs no estaba montado; detección OTG genérica para todas las consolas.
- New *USB diagnostics* screen with "Save report". / Nueva pantalla *Diagnóstico USB* con "Guardar informe".
- Stale sessions no longer block Wi-Fi/Cable. / Las sesiones viejas ya no bloquean Wi-Fi/Cable.
- muOS app without the Cable tile (muOS has Device Link). / App de muOS sin el cuadro Cable (muOS tiene Device Link).
- gpSP: new option *Start Link Connection* in Core Options to start or retry the link. / gpSP: nueva opción *Start Link Connection* (Comenzar conexión link) en Opciones del core para iniciar o reintentar el enlace: la consola se pausa y espera a que la otra también la elija; luego ambas reanudan enlazadas.
- gpSP: ROM sharing on by default (sent into the other console RAM only, never stored). / gpSP: compartir ROM activado por defecto (solo a la RAM de la otra consola, nunca se guarda).
- USB relay: cable link now works on kernels without USB network functions or TUN (e.g. RG353V dArkOS), fully in userspace. Order: muOS Device Link (TAP) → ECM/NCM → relay. / Relé USB: el cable ya funciona en kernels sin funciones de red USB ni TUN (p. ej. RG353V con dArkOS), todo desde la app. Orden: Device Link de muOS (TAP) → ECM/NCM → relé.
- Allwinner H700 (RG35XX family): USB role and power detection (sunxi otg_role, AXP drivevbus read-only). / Allwinner H700 (familia RG35XX): detección de rol USB y energía (otg_role sunxi, drivevbus AXP solo lectura).
- Wi-Fi: entering Wi-Fi turns the radio on and leaves the current network (restored on exit); consoles that cannot create a hotspot say so and keep Search; tool errors with exit 0 are no longer taken as success. / Wi-Fi: al entrar enciende la radio y deja la red actual (se restaura al salir); las consolas que no pueden crear red lo dicen y mantienen Buscar; los errores con código 0 ya no cuentan como éxito.
- USB diagnostics: report saved into the pixeltether folder; muOS shows that Device Link handles the cable; exact reason when the kernel lacks network gadget functions. / Diagnóstico USB: el informe se guarda en la carpeta pixeltether; en muOS indica que Device Link maneja el cable; motivo exacto cuando al kernel le faltan funciones de red USB.
- Diagnostics: full anonymised system report (device, display, controls, Wi-Fi, USB, kernel, software) saved as ports/pixeltether/pixeltether-diag.txt; safe to attach to a GitHub issue. Standalone port: packaging/diagnostics/PixelTether Diagnostics.sh. / Diagnóstico: informe completo y anonimizado del sistema (consola, pantalla, controles, Wi-Fi, USB, kernel, software) guardado en ports/pixeltether/pixeltether-diag.txt; se puede adjuntar a un issue de GitHub. Port suelto: packaging/diagnostics/PixelTether Diagnostics.sh.
