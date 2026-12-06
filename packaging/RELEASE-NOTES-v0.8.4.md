**PixelTether v0.8.4: pre-release, AI-generated, being tested on real consoles. / Pre-release, generado con IA, en pruebas en consolas reales.**

## English

v0.8.4 is a hotfix for Wi-Fi rooms, which broke in the field on v0.8.3. Update from the app (*Settings & status > Check
for update*). v0.8.0 to v0.8.3 stay available.

Evidence: the fixes come from field logs of an RG35XX-H (muOS), a Miyoo Flip (Knulli) and an RG353V (dArkOS). They
were checked on a PC with the app's test suite, using fake backends and fixture outputs. **Nothing in v0.8.4 has run
on a physical console yet.**

### Downloads

| File | What it is for |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares). Already includes both cores. |
| `PixelTether-v0.8.4.muxapp` | muOS app. Already includes both cores. |
| `PixelTether-v0.8.4-gpSP-core.zip` | gpSP link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.4-Gambatte-core.zip` | Gambatte link core alone (aarch64 + armhf), for manual install |
| `PixelTether-v0.8.4-Source.zip` | source code snapshot |

### Fixed
- **The room closed right after opening** ("the room ended 3 times right after opening", RG35XX-H and Miyoo Flip).
  Opening a room takes a few seconds, and up to 18 s on the Miyoo. The screen read an old "idle" status while it
  waited, thought the room had ended, and opened it again, which stopped the room that was still starting. Now:
  - the room is judged only after it has finished opening;
  - "connecting" or "waiting" counts as healthy, with up to 25 s of grace;
  - a second "open room" request while one is already starting keeps the first room and does not restart it.
- **Joining a room failed with "room not found"**:
  - on muOS, the firmware runs no Wi-Fi supplicant of its own. The app now starts its own temporary one for the join
    (driver nl80211, or wext for older Realtek drivers) and stops it when you leave;
  - on Knulli (ConnMan), the console was already connecting to the room by itself, and the reply "In progress" was
    taken as a failure. It now waits for the connection to finish.
- **Rooms are 2.4 GHz only** (channel 6). Some guests could not see or reach a 5 GHz room, because of their radio or
  because the country was not set. Reliability comes before speed, so the Wi-Fi country no longer affects rooms. The
  5 GHz option in *Settings & status* now applies only to other links.
- **Country list:** the list is the same on every console and in every language (sorted by country code). The
  "pending country" line is gone.
- **Consoles that can only join:**
  - when the chip cannot create a network, *Create room* says "This chip can only join";
  - joining still works with any driver;
  - Realtek drivers that list no access-point mode are still tried, and the result is checked.

### Please test
On each console (Miyoo Flip, RG35XX-H, RG353V):
1. Create a room and leave it open for at least 30 s. It must stay open.
2. Join it from each of the other two consoles.

If anything fails, send *Settings & status > Diagnostics* (the report and backend.log).

## Español

v0.8.4 es una corrección urgente de las salas Wi-Fi, que fallaban en v0.8.3. Actualiza desde la app (*Configuración y
estado > Buscar actualización*).

- **La sala se cerraba al abrirse.** La pantalla leía un estado viejo mientras la sala se abría y volvía a abrirla. Ahora
  espera a que termine de abrirse, con hasta 25 s de margen. Una segunda petición no reinicia una sala que todavía se
  está abriendo.
- **Unirse fallaba con "sala no encontrada".** En muOS la app arranca su propio wpa_supplicant temporal para unirse. En
  Knulli (ConnMan), la respuesta "In progress" ya no se toma como un fallo.
- **Las salas usan solo 2,4 GHz** (canal 6). El país de Wi-Fi ya no afecta a las salas.
- **Países:** la lista es la misma en todas las consolas, ordenada por código, y ya no aparece la línea de "país
  pendiente".
- **Chips que solo pueden unirse:** *Crear sala* dice "Este chip solo puede unirse". Unirse funciona con cualquier
  driver.

**Pruebas:** en cada consola, crea una sala y déjala abierta 30 s; luego únete desde las otras dos. Nada de v0.8.4 se ha
probado aún en una consola física.
