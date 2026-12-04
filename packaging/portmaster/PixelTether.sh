#!/bin/bash
# PixelTether launcher (PortMaster conventions). Runtime-free: needs only the
# firmware's Python 3 and libSDL2-2.0.so.0 (loaded via ctypes). Not tested on a device.
XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}

if [ -d "/opt/system/Tools/PortMaster/" ]; then
  controlfolder="/opt/system/Tools/PortMaster"
elif [ -d "/opt/tools/PortMaster/" ]; then
  controlfolder="/opt/tools/PortMaster"
elif [ -d "$XDG_DATA_HOME/PortMaster/" ]; then
  controlfolder="$XDG_DATA_HOME/PortMaster"
else
  controlfolder="/roms/ports/PortMaster"
fi

source $controlfolder/control.txt
[ -f "${controlfolder}/mod_${CFW_NAME}.txt" ] && source "${controlfolder}/mod_${CFW_NAME}.txt"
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
export SDL_GAMECONTROLLERCONFIG="$sdl_controllerconfig"
export PYTHONDONTWRITEBYTECODE=1
export LD_LIBRARY_PATH="$GAMEDIR/libs:$LD_LIBRARY_PATH"

PY=$(command -v python3)
if [ -z "$PY" ]; then
  echo "python3 not found"; pm_finish; exit 1
fi

$PY "$GAMEDIR/pixeltether.py"

pm_finish
