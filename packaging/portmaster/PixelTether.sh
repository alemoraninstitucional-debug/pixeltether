#!/bin/bash
# PixelTether launcher (PortMaster conventions). Runtime-free: needs only the
# firmware's Python 3 and libSDL2-2.0.so.0 (loaded via ctypes).
XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}

if [ -d "/PortMaster/" ]; then
  controlfolder="/PortMaster"
elif [ -d "/opt/system/Tools/PortMaster/" ]; then
  controlfolder="/opt/system/Tools/PortMaster"
elif [ -d "/opt/tools/PortMaster/" ]; then
  controlfolder="/opt/tools/PortMaster"
elif [ -d "/mnt/mmc/MUOS/PortMaster/" ]; then
  controlfolder="/mnt/mmc/MUOS/PortMaster"
elif [ -d "/mnt/sdcard/MUOS/PortMaster/" ]; then
  controlfolder="/mnt/sdcard/MUOS/PortMaster"
elif [ -d "$XDG_DATA_HOME/PortMaster/" ]; then
  controlfolder="$XDG_DATA_HOME/PortMaster"
else
  controlfolder="/roms/ports/PortMaster"
fi
PT_CONTROLFOLDER="$controlfolder"

source $controlfolder/control.txt
[ -f "${controlfolder}/mod_${CFW_NAME}.txt" ] && source "${controlfolder}/mod_${CFW_NAME}.txt"
# control.txt re-detects $controlfolder itself (it does not know the muOS locations): keep the folder
# we found so get_controls reads that PortMaster's gamecontrollerdb.txt.
if [ "$controlfolder" != "$PT_CONTROLFOLDER" ] && [ -f "$PT_CONTROLFOLDER/gamecontrollerdb.txt" ]; then
  controlfolder="$PT_CONTROLFOLDER"
  [ -f "$HOME/.config/SDL-GameControllerDB/gamecontrollerdb.txt" ] || SDLDBUSERFILE="$controlfolder/gamecontrollerdb.txt"
fi
get_controls

GAMEDIR="/$directory/ports/pixeltether"
cd "$GAMEDIR" || exit 1

> "$GAMEDIR/log.txt" && exec > >(tee "$GAMEDIR/log.txt") 2>&1

# The UI reads the pad through SDL2 itself, so gptokeyb is not started.
# Privilege hand-off for the backend (contract section 7): PT_ESUDO is PortMaster's $ESUDO ("sudo" or
# empty). Already root (e.g. muOS/Knulli control.txt hard-code ESUDO="") -> never call sudo, PT_ESUDO stays empty.
if [ "$(id -u)" = "0" ]; then
  export PT_ESUDO=""
else
  export PT_ESUDO="$ESUDO"
fi
export PIXELTETHER_CONF_DIR="$GAMEDIR/conf"
# the app's own rotating log (pixeltether.log) goes next to log.txt (which tees stdout/stderr)
export PIXELTETHER_LOG_DIR="${PIXELTETHER_LOG_DIR:-$GAMEDIR}"
# Header for log.txt: when/where/who (no secrets: PT_ESUDO only as yes/no)
echo "=== PixelTether launch $(date '+%Y-%m-%d %H:%M:%S') | firmware=${CFW_NAME:-unknown} | device=${DEVICE_NAME:-${DEVICE_INFO:-unknown}} | ESUDO set: $([ -n "$PT_ESUDO" ] && echo yes || echo no) | euid=$(id -u) | $(uname -sr) $(uname -m) ==="
# SDL controller setup exactly as PortMaster's SDL2 ports do it. control.txt exports
# SDL_GAMECONTROLLERCONFIG_FILE=$controlfolder/gamecontrollerdb.txt; get_controls then re-exports it as
# /tmp/gamecontrollerdb.txt (only the line of this device's GUID, or the whole database when the device is
# not recognised) and stores that file's text in $sdl_controllerconfig. Ports pass it on as
# SDL_GAMECONTROLLERCONFIG; SDL also reads SDL_GAMECONTROLLERCONFIG_FILE itself when the GameController
# subsystem starts. Both are in the environment before python/SDL start. The whole database is ~470 KB,
# more than one environment string may hold (E2BIG on exec), so the text variable is only exported when
# it is small; the _FILE variable then carries the mapping.
if [ -z "$SDL_GAMECONTROLLERCONFIG_FILE" ] && [ -f "$controlfolder/gamecontrollerdb.txt" ]; then
  export SDL_GAMECONTROLLERCONFIG_FILE="$controlfolder/gamecontrollerdb.txt"
fi
if [ -n "$sdl_controllerconfig" ] && [ "${#sdl_controllerconfig}" -lt 100000 ]; then
  export SDL_GAMECONTROLLERCONFIG="${SDL_GAMECONTROLLERCONFIG:-$sdl_controllerconfig}"
fi
# The app's first-run "Controls" screen is only the safety net for pads this database does not describe.
export PYTHONDONTWRITEBYTECODE=1
export LD_LIBRARY_PATH="$GAMEDIR/libs:$LD_LIBRARY_PATH"

PY=$(command -v python3)
if [ -z "$PY" ]; then
  echo "python3 not found"; pm_finish; exit 1
fi

$PY "$GAMEDIR/pixeltether.py"
# 77 = the in-app updater installed a new version: start it once more (cd again: the old folder was moved
# to pixeltether/.bak, so the current directory now points into the previous version)
if [ $? -eq 77 ]; then
  echo "=== PixelTether restarts after an update ==="
  cd "$GAMEDIR" || true
  $PY "$GAMEDIR/pixeltether.py"
fi

pm_finish
