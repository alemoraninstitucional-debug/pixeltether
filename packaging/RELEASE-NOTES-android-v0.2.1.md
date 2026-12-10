**PixelTether Room 0.2.1 (Android): pre-release, AI-generated, fixes from the first field test. / Pre-release, generado con IA, arreglos de la primera prueba real.**

## English

**Update now: 0.1.0 and 0.2.0 could not play.** The Android build tools stripped the bundled emulator cores, so their
checksum no longer matched the official list and the room refused every core ("could not add the phone's game",
consoles disconnected). Installs over 0.2.0 (same key) or *Check for update*.

### Fixed (field report)
- Consoles were disconnected right after R2 ("phone closed the connection"): bundled cores now match the official list
  byte for byte (the build refuses otherwise); a console's pairing can be reused (second R2, retries); the app's own
  probes no longer fill the pairing table; refusals always reach the console and the phone with their reason; slower
  uploads get more time (big games and save states).
- "Could not add the phone's game": the reason is shown in words (not a GBA game, file too big, permission lost, .zip,
  ...); the ROM is read safely.
- **The phone is always Player 1** when it plays, from the moment the room opens.
- **Start alone:** a game can start with only the phone (or the phone plus any consoles).
- **Different games per player** are allowed (only a notice is shown).
- *Update official cores* now always tells what it found (today: no newer official Android builds published yet).

Evidence: PC (x86_64) with the real cores and the real link server; nothing in this release has run on a phone or a physical console yet.

## Español

**Actualiza ya: la 0.1.0 y la 0.2.0 no podían jugar.** Las herramientas de compilación de Android recortaban los núcleos
incluidos, su huella ya no coincidía con la lista oficial y la sala rechazaba todos ("no se pudo añadir el juego del
celular", consolas desconectadas). Se instala encima de la 0.2.0 (misma llave) o con *Check for update*.

### Arreglado (reporte de campo)
- Las consolas se desconectaban justo después de R2 ("el celular cerró la conexión"): los núcleos incluidos ahora
  coinciden byte a byte con la lista oficial (si no, la compilación falla); el emparejamiento de una consola se puede
  reutilizar (segundo R2, reintentos); las sondas de la app ya no llenan la tabla de emparejamiento; los rechazos
  siempre llegan con su motivo a la consola y al celular; las subidas lentas tienen más tiempo (juegos grandes y estados).
- "No se pudo añadir el juego del celular": se muestra el motivo en palabras (no es un juego de GBA, archivo muy grande,
  permiso perdido, .zip, ...); el ROM se lee de forma segura.
- **El celular siempre es el Jugador 1** cuando juega, desde que se abre la sala.
- **Empezar solo:** se puede iniciar con solo el celular (o el celular más cualquier número de consolas).
- **Juegos distintos por jugador** están permitidos (solo se muestra un aviso).
- *Update official cores* ahora siempre dice qué encontró (hoy: aún no hay builds oficiales de Android más nuevas).

Evidencia: PC (x86_64) con los núcleos y el servidor reales; nada de esta versión ha corrido todavía en un celular ni en una consola física.
