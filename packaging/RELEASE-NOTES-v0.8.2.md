**PixelTether v0.8.2: pre-release, AI-generated, being tested on real consoles. / Pre-release, generado con IA, en pruebas en consolas reales.**

## English

v0.8.2 changes how two consoles find each other over Wi-Fi (rooms), gives Pixelthe new jobs, makes the cable warning
easier to see, cleans up duplicate cores left by older versions, gives the cores their own versions and updater, asks
for the connection mode after a Wi-Fi link and lets you choose the Wi-Fi band. Update from the app (*Status & diagnostics > Check
for update*); v0.8.0 and v0.8.1 stay available.

Evidence: everything below was checked on PC (local), with ARM builds under QEMU, with simulated firmware trees and
fakes, and the Wi-Fi timings on virtual radios (mac80211_hwsim). **Nothing new in v0.8.2 has run on a physical console
yet.**

### Downloads

| File | What it is for |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Already includes both cores. |
| `PixelTether-v0.8.2.muxapp` | muOS app. Already includes both cores. |
| `PixelTether-v0.8.2-gpSP-core.zip` | gpSP link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.2-Gambatte-core.zip` | Gambatte link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.2-Source.zip` | source code snapshot |

### What's new
- **Wi-Fi rooms.** Wi-Fi Direct now starts with a choice: **Create room** on one console, **Search rooms** on the
  other. The room waits (*"Waiting... I'm <name>"*, Pixelthe looking around) until someone joins or you press B. The
  search fills its list live, one floating Pixelthe per room; pick **Join <name>**. The room asks *"<name> wants to
  link. Accept?"* (A = yes, B = no); no answer in 60 s: *"<name> did not answer"*. No codes to type. Consoles whose
  radio cannot run an access point go straight to the search. The room uses 2.4 GHz channel 6 when NetworkManager
  allows it. The v0.8.1 automatic mode is gone. Both consoles should run v0.8.2.
- **Duplicate cores cleaned up.** A tester saw more and more cores after each update. Found cause (reproduced in a
  simulated muOS tree with the real v0.7 / v0.8.0 / v0.8.1 installers, not on a console): v0.7 put its `.info` files
  in another folder than v0.8, older install paths were forgotten without deleting the files, and the updater kept a
  full copy of the previous cores in `<app>/.bak`. Now every install, update and app start removes leftovers that are
  provably ours (our file name plus the PixelTether marker, or a checksum we installed), never stock or other cores,
  logs every removal, and *Diagnostics* shows **Cores installed: N** and lists any duplicate. After the cleanup:
  exactly one gpSP and one Gambatte PixelTether core.
- **Bigger scared Pixelthe** on the cable warning (beside the text on 640x480, above it on 320x240), with shorter
  texts.
- **Cores with their own versions.** gpSP and Gambatte are now version 1.0.0 each (shown in *Status & diagnostics*:
  *"Cores: gpSP 1.0.0 OK / Gambatte 1.0.0 OK"*). New core versions are published as separate core releases
  (`gambatte-v1.1.0`...): *Check for update* then downloads **only the changed core** (*"Only cores: Gambatte 1.0.1,
  480 KB. Update?"*), not the whole app, with the same checks as app updates. A modified, corrupt or outdated installed
  core is reported and fixed with **Repair cores**. Future cores (SNES, NES, Neo Geo...) can arrive the same way
  without a new app version.
- **Connection mode after a Wi-Fi link.** When both consoles are linked over Wi-Fi, a popup offers **Normal /
  Optimized / Turbo**. Optimized (default) prioritises game packets and stops background scans but leaves Wi-Fi power
  saving alone; Turbo also turns power saving off (more battery, restored when you disconnect). B keeps the
  highlighted mode. Each console chooses for itself. Not shown for USB.
- **Wi-Fi band.** *Status & diagnostics > Wi-Fi band: 2.4 GHz / 5 GHz*. 2.4 GHz is the default and the most
  compatible; 5 GHz usually has less interference and latency but less range through walls. 5 GHz is only offered
  when your radio and Wi-Fi region allow creating a room there (checked, never changed); otherwise the row says why.
  If a 5 GHz room does not start, it opens on 2.4 GHz and tells you. *Search rooms* finds rooms on both bands and shows
  the band of each.

### Tester request
Please try Wi-Fi rooms between two consoles and tell us in the compatibility thread how long *Search rooms* took to
show the room, and whether *Create room* worked on your firmware. If you had duplicate cores, open *Diagnostics*
after updating and tell us what *Cores installed* says. If your console offers 5 GHz in *Wi-Fi band*, try a room on
5 GHz and tell us whether it opened on 5 GHz (the room screen says so) and whether the other console found it.

---

## Español

La v0.8.2 cambia cómo dos consolas se encuentran por Wi-Fi (salas), le da trabajos nuevos a Pixelthe, hace más
visible el aviso del cable, limpia los cores duplicados que dejaban versiones anteriores, da a los cores sus propias
versiones y actualizador, pregunta el modo de conexión tras enlazar por Wi-Fi y deja elegir la banda Wi-Fi. Actualiza desde la app
(*Diagnóstico y estado > Buscar actualización*); la v0.8.0 y la v0.8.1 siguen disponibles.

Evidencia: todo lo de abajo se comprobó en PC (local), con compilaciones ARM bajo QEMU, con árboles de firmware
simulados y falsos, y los tiempos de Wi-Fi con radios virtuales (mac80211_hwsim). **Nada nuevo de la v0.8.2 se ha
ejecutado aún en una consola física.**

### Descargas

| Archivo | Para qué sirve |
|---|---|
| `pixeltether.zip` | app de PortMaster (la mayoría de firmwares). Ya incluye los dos cores. |
| `PixelTether-v0.8.2.muxapp` | app para muOS. Ya incluye los dos cores. |
| `PixelTether-v0.8.2-gpSP-core.zip` | solo el core de enlace gpSP (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8.2-Gambatte-core.zip` | solo el core de enlace Gambatte (aarch64 + armhf), para instalar a mano |
| `PixelTether-v0.8.2-Source.zip` | copia del código fuente |

### Novedades
- **Salas Wi-Fi.** Wi-Fi Direct empieza ahora con una elección: **Crear sala** en una consola, **Buscar salas** en la
  otra. La sala espera (*"Esperando... soy <nombre>"*, con Pixelthe mirando a los lados) hasta que alguien se una o
  pulses B. La búsqueda llena su lista en directo, un Pixelthe flotando por sala; elige **Unirse a <nombre>**. La sala
  pregunta *"<nombre> quiere enlazarse. ¿Aceptar?"* (A = sí, B = no); sin respuesta en 60 s: *"<nombre> no
  respondió"*. Sin códigos que escribir. Las consolas cuya radio no puede crear un punto de acceso van directas a la
  búsqueda. La sala usa el canal 6 de 2,4 GHz cuando NetworkManager lo permite. El modo automático de la v0.8.1
  desaparece. Las dos consolas deberían usar la v0.8.2.
- **Cores duplicados, limpiados.** Un tester veía cada vez más cores tras cada actualización. Causa encontrada
  (reproducida en un árbol de muOS simulado con los instaladores reales de la v0.7 / v0.8.0 / v0.8.1, no en una
  consola): la v0.7 ponía sus `.info` en otra carpeta que la v0.8, las rutas de instalaciones anteriores se olvidaban
  sin borrar los archivos, y el actualizador guardaba una copia completa de los cores anteriores en `<app>/.bak`.
  Ahora cada instalación, actualización e inicio de la app borra los sobrantes que se demuestra que son nuestros
  (nuestro nombre de archivo y la marca PixelTether, o una suma de comprobación que instalamos), nunca cores del
  sistema ni ajenos, registra cada borrado, y *Diagnóstico* muestra **Cores instalados: N** y lista cualquier
  duplicado. Tras la limpieza: exactamente un core gpSP y uno Gambatte de PixelTether.
- **Pixelthe asustado más grande** en el aviso del cable (junto al texto en 640x480, encima en 320x240), con textos
  más cortos.
- **Cores con versión propia.** gpSP y Gambatte son ahora la versión 1.0.0 cada uno (se ve en *Diagnóstico y estado*:
  *"Cores: gpSP 1.0.0 OK / Gambatte 1.0.0 OK"*). Las versiones nuevas de un core se publican como releases de core
  aparte (`gambatte-v1.1.0`...): *Buscar actualización* descarga entonces **solo el core que cambió** (*"Solo cores:
  Gambatte 1.0.1, 480 KB. ¿Actualizar?"*), no la app entera, con las mismas comprobaciones que las actualizaciones de
  la app. Un core instalado modificado, dañado o antiguo se indica y se arregla con **Reparar cores**. Los cores
  futuros (SNES, NES, Neo Geo...) podrán llegar igual sin una versión nueva de la app.
- **Modo de conexión tras enlazar por Wi-Fi.** Cuando las dos consolas se enlazan por Wi-Fi, una ventana ofrece
  **Normal / Optimizado / Turbo**. Optimizado (por defecto) da prioridad a los paquetes del juego y para las búsquedas
  de fondo, pero no toca el ahorro de energía del Wi-Fi; Turbo además lo quita (más batería, se restaura al
  desconectar). B deja el modo marcado. Cada consola elige por su cuenta. No aparece con USB.
- **Banda Wi-Fi.** *Diagnóstico y estado > Banda Wi-Fi: 2.4 GHz / 5 GHz*. 2.4 GHz es la de por defecto y la más
  compatible; 5 GHz suele tener menos interferencias y latencia pero menos alcance a través de paredes. 5 GHz solo se
  ofrece si tu radio y tu región Wi-Fi permiten crear una sala ahí (se comprueba, nunca se cambia); si no, la fila
  dice por qué. Si una sala en 5 GHz no arranca, se abre en 2.4 GHz y te lo dice. *Buscar salas* encuentra salas en
  las dos bandas y muestra la banda de cada una.

### Petición a testers
Prueba las salas Wi-Fi entre dos consolas y cuéntanos en el hilo de compatibilidad cuánto tardó *Buscar salas* en
mostrar la sala y si *Crear sala* funcionó en tu firmware. Si tenías cores duplicados, abre *Diagnóstico* después de
actualizar y dinos qué dice *Cores instalados*. Si tu consola ofrece 5 GHz en *Banda Wi-Fi*, prueba una sala en
5 GHz y dinos si se abrió en 5 GHz (la pantalla de la sala lo dice) y si la otra consola la encontró.
