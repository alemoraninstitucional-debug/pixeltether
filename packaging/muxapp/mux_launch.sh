#!/bin/bash
# HELP: PixelTether - Plug & Play & Transfer. Link two handhelds for local multiplayer.
# ICON: pixeltether
# muOS application launcher (runs only on muOS).
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1
if [ -r /opt/muos/script/var/retro.sh ]; then
    # muOS 2612 has no stage.sh: retro.sh loads what it needs by itself
    [ -r /opt/muos/script/var/stage.sh ] && . /opt/muos/script/var/stage.sh
    . /opt/muos/script/var/retro.sh
    if command -v SETUP_APP >/dev/null 2>&1; then SETUP_APP "pixeltether" ""; fi
fi
unset LD_PRELOAD
# Same as the PortMaster launcher: everything printed to stdout/stderr also goes to log.txt
if : > "$APP_DIR/log.txt" 2>/dev/null; then exec > >(tee "$APP_DIR/log.txt") 2>&1; fi
# muOS apps run as root: no sudo wrapper (the backend uses PT_ESUDO only when it is not root)
export PT_ESUDO=""
export PIXELTETHER_FIRMWARE=muos          # muOS app: no Cable tile (muOS has its own Device Link)
export PIXELTETHER_CONF_DIR="$APP_DIR/conf"
export PIXELTETHER_LOG_DIR="${PIXELTETHER_LOG_DIR:-$APP_DIR}"
export PYTHONDONTWRITEBYTECODE=1
# Controller mapping exactly as PortMaster ports do it (verified against PortMaster-GUI control.txt):
# source control.txt, then mod_<CFW_NAME>.txt (mod_muOS.txt), then get_controls, which exports
# SDL_GAMECONTROLLERCONFIG_FILE=/tmp/gamecontrollerdb.txt (this device's line, or the whole database when
# the device is unknown) and fills $sdl_controllerconfig. SDL reads the _FILE variable itself at init; the
# text variable is exported only when small (the whole database is ~470 KB, too big for one environment
# string). Without PortMaster the app uses the first gamecontrollerdb.txt it finds, else SDL's built-ins,
# plus its own first-run "Controls" screen.
PM_DIR=""
for d in /PortMaster /mnt/mmc/MUOS/PortMaster /mnt/sdcard/MUOS/PortMaster /mnt/union/ports/PortMaster \
         /opt/system/Tools/PortMaster /opt/tools/PortMaster /roms/ports/PortMaster; do
    if [ -r "$d/control.txt" ]; then PM_DIR="$d"; break; fi
done
if [ -n "$PM_DIR" ]; then
    controlfolder="$PM_DIR"
    . "$PM_DIR/control.txt" >/dev/null 2>&1
    # control.txt re-detects $controlfolder without knowing the muOS folders: put ours back
    if [ "$controlfolder" != "$PM_DIR" ]; then
        controlfolder="$PM_DIR"
        [ -f "$HOME/.config/SDL-GameControllerDB/gamecontrollerdb.txt" ] || SDLDBUSERFILE="$controlfolder/gamecontrollerdb.txt"
    fi
    [ -f "$controlfolder/mod_${CFW_NAME}.txt" ] && . "$controlfolder/mod_${CFW_NAME}.txt" >/dev/null 2>&1
    command -v get_controls >/dev/null 2>&1 && get_controls >/dev/null 2>&1
    if [ -n "$sdl_controllerconfig" ] && [ "${#sdl_controllerconfig}" -lt 100000 ]; then
        export SDL_GAMECONTROLLERCONFIG="${SDL_GAMECONTROLLERCONFIG:-$sdl_controllerconfig}"
    fi
fi
if [ ! -f "$SDL_GAMECONTROLLERCONFIG_FILE" ]; then      # not set, or muOS named a map it has not built
    for f in "$PM_DIR/gamecontrollerdb.txt" /opt/muos/device/control/gamecontrollerdb/modern.txt \
             /opt/muos/device/control/gamecontrollerdb/retro.txt /opt/muos/device/current/control/gamecontrollerdb.txt \
             /opt/muos/share/info/gamecontrollerdb.txt /usr/lib/gamecontrollerdb.txt \
             /usr/share/SDL2/gamecontrollerdb.txt; do
        if [ -f "$f" ]; then export SDL_GAMECONTROLLERCONFIG_FILE="$f"; break; fi
    done
fi

# Header for log.txt: when/where/who (no secrets: PT_ESUDO only as yes/no)
echo "=== PixelTether launch $(date '+%Y-%m-%d %H:%M:%S') | firmware=${CFW_NAME:-unknown} | device=${DEVICE_NAME:-${DEVICE_INFO:-unknown}} | ESUDO set: $([ -n "$PT_ESUDO" ] && echo yes || echo no) | euid=$(id -u) | $(uname -sr) $(uname -m) ==="
if command -v python3 >/dev/null 2>&1; then
    python3 "$APP_DIR/pixeltether.py"
    # 77 = the in-app updater installed a new version into this folder: start it once more
    if [ $? -eq 77 ]; then
        echo "=== PixelTether restarts after an update ==="
        cd "$APP_DIR" || true
        python3 "$APP_DIR/pixeltether.py"
    fi
else
    echo 'python3 not available'
fi
