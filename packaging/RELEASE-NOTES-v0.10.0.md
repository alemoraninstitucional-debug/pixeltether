**PixelTether v0.10.0: pre-release, AI-generated, tested on PC only (not yet on a physical console). / PixelTether v0.10.0: pre-release, generado con IA, probado solo en PC (aún no en una consola física).**

## English

- **Install and update cores:** the cores action is now "Install and update". It finds PixelTether cores left by older
  versions (even if the app's records lost them), replaces them with the new ones, and lists what was installed,
  updated or left unchanged. Cores that are not PixelTether's are never overwritten.
- **muOS 2606 (Andromeda):** support for the single `core.json` core list. PixelTether cores appear as one more choice
  next to the stock ones; standalone emulators and the stock default are left alone.
- **muOS Pickles:** on muOS with its own frontend (Pickles), PixelTether no longer writes the per-folder launch scripts
  that forced RetroArch. Old ones are removed on Install and update (only unmodified PixelTether scripts). Pick the
  PixelTether core in muOS core options, with Pickles or RetroArch.
- **Wi-Fi repair:** the app remembers how Wi-Fi was before a room and restores it afterwards; new "Repair Wi-Fi" for a
  console whose Wi-Fi stayed blocked (seen on RG353V / dArkOS). NetworkManager's state file is never edited directly.
- **Security:** pairing and phone-room connection hardening (per-connection keys, replay refused, bounded uploads,
  UDP echo limits). Older consoles keep working once per pairing.
- Bundles gpSP 2.3.0 and Gambatte 1.3.1.

Evidence: PC test suites (backend 1166 tests, UI 386 tests, link and room suites). Not yet run on a physical console.

## Español

- **Instalar y actualizar cores:** la acción de cores ahora es "Instalar y actualizar". Encuentra los cores de PixelTether
  que dejaron versiones anteriores (aunque la app haya perdido su registro), los reemplaza por los nuevos y muestra
  qué se instaló, qué se actualizó y qué quedó igual. Nunca sobrescribe cores que no son de PixelTether.
- **muOS 2606 (Andromeda):** soporte para la lista única de cores `core.json`. Los cores de PixelTether aparecen como
  una opción más junto a los originales; los emuladores standalone y el predeterminado de muOS no se tocan.
- **Pickles de muOS:** en muOS con su propio emulador (Pickles), PixelTether ya no crea los scripts por carpeta que
  obligaban a usar RetroArch. Los anteriores se quitan al Instalar y actualizar (solo los de PixelTether sin cambios).
  Elige el core PixelTether en las opciones de core de muOS, con Pickles o RetroArch.
- **Reparar Wi-Fi:** la app recuerda cómo estaba el Wi-Fi antes de una sala y lo deja igual al terminar; nuevo
  "Reparar Wi-Fi" para una consola que quedó con el Wi-Fi bloqueado (visto en RG353V / dArkOS). Nunca se edita
  directamente el archivo de estado de NetworkManager.
- **Seguridad:** emparejamiento y conexión con el celular reforzados (clave por conexión, repeticiones rechazadas,
  subidas limitadas, eco UDP limitado). Las consolas con versiones anteriores siguen funcionando una vez por emparejamiento.
- Incluye gpSP 2.3.0 y Gambatte 1.3.1.

Evidencia: pruebas en PC (backend 1166 pruebas, interfaz 386, enlace y salas). Aún sin probar en una consola física.
