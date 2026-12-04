"""Adds backend message keys missing from locales/en.json and es.json (keeps order, 2-space)."""
import json, collections
A = '/root/gbl/v07/src/app/pixeltether/locales/'
K = {
 "msg.already_active": ("A connection is already active. Disconnect first.", "Ya hay una conexión activa. Desconecta primero."),
 "msg.backup_missing": ("The saved default core backup was not found.", "No se encontró la copia del núcleo predeterminado."),
 "msg.bad_args": ("Invalid request.", "Solicitud no válida."),
 "msg.cancelled": ("Cancelled.", "Cancelado."),
 "msg.connecting": ("Connecting…", "Conectando…"),
 "msg.core_dir_escape": ("Refused: that path is outside the cores folder.", "Rechazado: esa ruta está fuera de la carpeta de núcleos."),
 "msg.core_dir_missing": ("The cores folder was not found.", "No se encontró la carpeta de núcleos."),
 "msg.core_dir_readonly": ("The cores folder is read-only on this firmware.", "La carpeta de núcleos es de solo lectura en este firmware."),
 "msg.core_exists_foreign": ("A different core with that name is already installed. It was left untouched.", "Ya hay otro núcleo con ese nombre. No se ha modificado."),
 "msg.core_hash_mismatch": ("The core file is damaged (checksum mismatch).", "El archivo del núcleo está dañado (suma de verificación distinta)."),
 "msg.core_install_failed": ("The core could not be installed. Nothing was changed.", "No se pudo instalar el núcleo. No se cambió nada."),
 "msg.core_missing_in_package": ("This package does not include that core.", "Este paquete no incluye ese núcleo."),
 "msg.core_not_installed": ("That core is not installed.", "Ese núcleo no está instalado."),
 "msg.core_system_mismatch": ("That core does not support this system.", "Ese núcleo no es compatible con este sistema."),
 "msg.core_unknown": ("Unknown core.", "Núcleo desconocido."),
 "msg.core_wrong_partition": ("Refused: the cores folder is not on the firmware's own storage.", "Rechazado: la carpeta de núcleos no está en el almacenamiento del firmware."),
 "msg.cores_unavailable": ("Core management is not available.", "La gestión de núcleos no está disponible."),
 "msg.default_already_set": ("It is already the default core.", "Ya es el núcleo predeterminado."),
 "msg.default_modified": ("The default core was changed outside this app. Restore it manually.", "El núcleo predeterminado se cambió fuera de esta app. Restáuralo manualmente."),
 "msg.default_not_set": ("No default core was changed by this app.", "Esta app no cambió ningún núcleo predeterminado."),
 "msg.firmware_unsupported": ("This firmware does not allow installing cores from apps.", "Este firmware no permite instalar núcleos desde apps."),
 "msg.group_failed": ("The Wi-Fi Direct group could not be created.", "No se pudo crear el grupo Wi-Fi Direct."),
 "msg.internal": ("Something went wrong.", "Algo salió mal."),
 "msg.invalid_system": ("Unknown system.", "Sistema desconocido."),
 "msg.link_down": ("The connection was lost.", "Se perdió la conexión."),
 "msg.menu_pause_off": ("RetroArch keeps games running in its menu. Turn on \"Pause content when menu is active\" so opening the menu ends the link cleanly.", "RetroArch sigue ejecutando el juego en su menú. Activa \"Pausar contenido al activar el menú\" para que abrir el menú cierre el enlace correctamente."),
 "msg.no_lan": ("No LAN or Wi-Fi network connection was found.", "No se encontró conexión LAN o Wi-Fi."),
 "msg.no_space": ("Not enough free space.", "No hay espacio libre suficiente."),
 "msg.not_connected": ("Not connected.", "Sin conexión."),
 "msg.peer_lost": ("The other console stopped responding.", "La otra consola dejó de responder."),
 "msg.permission_denied": ("Permission denied.", "Permiso denegado."),
 "msg.playlist_missing": ("The playlist for that system was not found.", "No se encontró la lista de ese sistema."),
 "msg.restore_default_first": ("Restore the previous default core first.", "Restaura primero el núcleo predeterminado anterior."),
 "msg.restore_failed": ("Network settings could not be fully restored. Restart the console.", "No se pudo restaurar del todo la red. Reinicia la consola."),
 "msg.route_conflict": ("That network conflicts with your current Wi-Fi.", "Esa red entra en conflicto con tu Wi-Fi actual."),
 "msg.searching": ("Searching…", "Buscando…"),
 "msg.usb_busy": ("The USB port is in use by another function.", "El puerto USB está en uso por otra función."),
}
for i, lang in enumerate(("en", "es")):
    p = A + lang + '.json'
    d = json.load(open(p, encoding='utf-8'), object_pairs_hook=collections.OrderedDict)
    n = 0
    for k, v in K.items():
        if k not in d:
            d[k] = v[i]; n += 1
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=2); f.write('\n')
    print(lang, 'added', n)
