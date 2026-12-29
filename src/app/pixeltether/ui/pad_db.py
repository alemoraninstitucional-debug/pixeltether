"""Where a SDL gamecontrollerdb.txt can be found when the launcher did not export one.

PortMaster ports get their mapping from PortMaster's control.txt/get_controls, which export
SDL_GAMECONTROLLERCONFIG (the line of the current device) and SDL_GAMECONTROLLERCONFIG_FILE
(PortMaster's gamecontrollerdb.txt); SDL reads both itself when the GameController subsystem
starts, so nothing else is needed. On firmwares that do not source PortMaster (muOS app
launcher) we look for the firmware's or PortMaster's database and add it before opening devices.
"""
import os

CANDIDATES = (
    # PortMaster installs
    "/mnt/mmc/MUOS/PortMaster/gamecontrollerdb.txt",
    "/mnt/sdcard/MUOS/PortMaster/gamecontrollerdb.txt",
    "/mnt/union/ports/PortMaster/gamecontrollerdb.txt",
    "/opt/system/Tools/PortMaster/gamecontrollerdb.txt",
    "/opt/tools/PortMaster/gamecontrollerdb.txt",
    "/roms/ports/PortMaster/gamecontrollerdb.txt",
    # firmware databases (muOS keeps its own next to the system SDL2)
    "/opt/muos/device/control/gamecontrollerdb/modern.txt",     # 2612: one file per button layout
    "/opt/muos/device/control/gamecontrollerdb/retro.txt",
    "/opt/muos/device/current/control/gamecontrollerdb.txt",
    "/opt/muos/share/info/gamecontrollerdb.txt",
    "/usr/lib/gamecontrollerdb.txt",
    "/usr/share/SDL2/gamecontrollerdb.txt",
)


def find_db(env=None, candidates=CANDIDATES):
    env = os.environ if env is None else env
    xdg = env.get("XDG_DATA_HOME") or os.path.join(env.get("HOME", ""), ".local", "share")
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gamecontrollerdb.txt")
    paths = [here, os.path.join(xdg, "PortMaster", "gamecontrollerdb.txt")]
    cf = env.get("controlfolder")
    if cf:
        paths.insert(0, os.path.join(cf, "gamecontrollerdb.txt"))
    for p in paths + list(candidates):
        if os.path.isfile(p):
            return p
    return None
