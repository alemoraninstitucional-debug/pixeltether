**PixelTether v0.8.3: pre-release, AI-generated, being tested on real consoles. / Pre-release, generado con IA, en pruebas en consolas reales.**

## English

v0.8.3 fixes 5 GHz rooms on consoles that fall back to the world Wi-Fi region when they leave your network, renames
*Status & diagnostics* to **Settings & status**, and adds a **Wi-Fi** section with network search, an on-screen
keyboard for passwords and *Forget network*. Update from the app (*Settings & status > Check for update*); v0.8.0,
v0.8.1 and v0.8.2 stay available.

Evidence: everything below was checked on PC with fixture outputs of `iw`, `nmcli`, `connmanctl`, `iwctl` and
wpa_supplicant, and the UI with a fake backend at 320x240 to 1920x1080. **Nothing new in v0.8.3 has run on a physical
console yet.**

### Downloads

| File | What it is for |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Already includes both cores. |
| `PixelTether-v0.8.3.muxapp` | muOS app. Already includes both cores. |
| `PixelTether-v0.8.3-gpSP-core.zip` | gpSP link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.3-Gambatte-core.zip` | Gambatte link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.3-Source.zip` | source code snapshot |

### Fixed
- **5 GHz room refused with "not allowed in your region"** (RG353V, dArkOS; reported with a log). The console learns
  its Wi-Fi country (MX in the report) from your router only while it is connected; creating a room disconnects it and
  the kernel goes back to the world region 00, where 5 GHz rooms are not allowed. Now the country is handled
  automatically, without asking you: the one learned from your Wi-Fi network (remembered per console), else the one
  the access points nearby advertise (majority; a tie counts as unknown, no country is ever guessed). It is set only
  for the room (`iw reg set`, recorded and put back when the room closes or after a crash) and only when the console is
  in the world region; rooms still never use radar (DFS) channels. If no country can be determined: *"Could not
  determine the Wi-Fi country (no nearby network advertises it): room on 2.4 GHz"*. If the driver ignores it: *"Your
  Wi-Fi did not accept the Wi-Fi country..."*. The log now records the region before and after, where the country came
  from and the channel.
- **5 GHz greyed out on the RG35XX-H.** It showed the world region 00 with no country to learn. The option is now
  greyed out only when the radio cannot host a 5 GHz room. The check now looks only at the radio that will host the
  room (this console has two, and its `iw list` starts with the second one) and logs the station state and the reason.

### New
- **Settings & status** (was *Status & diagnostics*; *Config. y estado* on the smallest screens in Spanish).
- **Wi-Fi section**: Wi-Fi on/off, the current network (name, IP, signal), **Search networks** (strongest first, padlock,
  signal bars, 2.4 / 5 GHz), join open networks directly and secured ones (WPA/WPA2/WPA3-SAE) with the **on-screen
  keyboard** (D-pad moves, A types, B deletes, X shows / hides the password, Y switches abc / ABC / 123 / #+=, Start
  confirms, Select cancels), *Other network...* for hidden ones, **Forget network**. Precise results: wrong password,
  out of range, timeout, no IP address (DHCP). Networks are saved the firmware's own way (NetworkManager on
  dArkOS / ArkOS, ConnMan on ROCKNIX / Knulli / AmberELEC, iwd, wpa_supplicant on muOS), so the system's Wi-Fi settings
  see them. The password never goes into a command line or a log; network names are masked in the backend log. The
  network you join becomes the one the console returns to after a room. Where the firmware's tool is not supported:
  *"Use your system's Wi-Fi settings"*. Optional *Advanced > Wi-Fi country* override (never asked).

### Tester request
On a console where 5 GHz failed before, set *Wi-Fi band* to 5 GHz, create a room and tell us what the room screen says;
please attach `backend.log` (lines starting with *wifi country* and *wifi room*). Try *Search networks* and joining your
own network, and tell us your firmware and whether the network still shows in the system's Wi-Fi settings afterwards.

## Español

v0.8.3 arregla las salas en 5 GHz en consolas que vuelven a la región Wi-Fi mundial al salir de tu red, cambia el nombre
de *Diagnóstico y estado* a **Configuración y estado** y añade una sección **Wi-Fi** para buscar redes, con teclado en
pantalla para la contraseña y *Olvidar red*. Actualiza desde la app (*Configuración y estado > Buscar actualización*);
v0.8.0, v0.8.1 y v0.8.2 siguen disponibles.

Evidencia: todo se comprobó en PC con salidas de ejemplo de `iw`, `nmcli`, `connmanctl`, `iwctl` y wpa_supplicant, y la
interfaz con un backend simulado de 320x240 a 1920x1080. **Nada nuevo de v0.8.3 se ha ejecutado aún en una consola
física.**

### Corregido
- **Sala en 5 GHz rechazada con "tu región no lo permite"** (RG353V, dArkOS; reportado con registro). La consola aprende
  su país Wi-Fi (MX en el reporte) de tu router solo mientras está conectada; al crear la sala se desconecta y el kernel
  vuelve a la región mundial 00, donde no se permiten salas en 5 GHz. Ahora el país se maneja solo, sin preguntarte: el
  aprendido de tu red Wi-Fi (se recuerda por consola) o, si no, el que anuncian las redes cercanas (por mayoría; un
  empate cuenta como desconocido, nunca se inventa un país). Se pone solo para la sala (`iw reg set`, registrado y
  quitado al cerrar la sala o tras un fallo) y solo si la consola está en la región mundial; las salas siguen sin usar
  canales de radar (DFS). Si no se puede saber el país: *"No se pudo determinar el país Wi-Fi (no hay redes cerca que lo
  indiquen): sala en 2.4 GHz"*. Si el driver lo ignora: *"Tu Wi-Fi no aceptó el país Wi-Fi..."*. El registro anota la
  región antes y después, de dónde salió el país y el canal.
- **5 GHz en gris en la RG35XX-H.** Mostraba la región mundial 00 sin país que aprender. Ahora la opción solo sale en
  gris si la radio no puede crear una sala en 5 GHz. La comprobación mira solo la radio que tendrá la sala (esta consola
  tiene dos y su `iw list` empieza por la segunda) y registra el estado de la conexión y el motivo.

### Nuevo
- **Configuración y estado** (antes *Diagnóstico y estado*; *Config. y estado* en las pantallas más pequeñas).
- **Sección Wi-Fi**: Wi-Fi sí/no, la red actual (nombre, IP, señal), **Buscar redes** (la más fuerte primero, candado,
  barras de señal, 2.4 / 5 GHz), conectarse a redes abiertas directamente y a las protegidas (WPA/WPA2/WPA3-SAE) con el
  **teclado en pantalla** (la cruceta mueve, A escribe, B borra, X muestra / oculta la contraseña, Y cambia abc / ABC /
  123 / #+=, Start confirma, Select cancela), *Otra red...* para redes ocultas, **Olvidar red**. Resultados precisos:
  contraseña incorrecta, fuera de alcance, tiempo agotado, sin dirección IP (DHCP). Las redes se guardan como lo hace el
  firmware (NetworkManager en dArkOS / ArkOS, ConnMan en ROCKNIX / Knulli / AmberELEC, iwd, wpa_supplicant en muOS), así
  que la configuración Wi-Fi del sistema las ve. La contraseña nunca va en una línea de comandos ni en un registro; los
  nombres de red se ocultan en el registro del backend. La red a la que te conectas es a la que vuelve la consola
  después de una sala. Donde la herramienta del firmware no está soportada: *"Usa la configuración Wi-Fi de tu
  sistema"*. Ajuste opcional *Avanzado > País Wi-Fi* (nunca se pregunta).

### Pedido a testers
En una consola donde 5 GHz fallaba, pon *Banda Wi-Fi* en 5 GHz, crea una sala y cuéntanos qué dice la pantalla de la
sala; adjunta `backend.log` (líneas que empiezan por *wifi country* y *wifi room*). Prueba *Buscar redes* y conectarte a
tu red, y dinos tu firmware y si la red sigue apareciendo después en la configuración Wi-Fi del sistema.
