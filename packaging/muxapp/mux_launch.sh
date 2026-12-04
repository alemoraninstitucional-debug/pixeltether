#!/bin/sh
# HELP: PixelTether - Plug & Play & Transfer. Link two handhelds for local multiplayer.
# ICON: network
# muOS application launcher (runs only on muOS; untested on a device).
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1
if [ -r /opt/muos/script/var/stage.sh ] && [ -r /opt/muos/script/var/retro.sh ]; then
    . /opt/muos/script/var/stage.sh
    . /opt/muos/script/var/retro.sh
    if command -v SETUP_APP >/dev/null 2>&1; then SETUP_APP "pixeltether" ""; fi
fi
unset LD_PRELOAD
# muOS apps run as root: no sudo wrapper (the backend uses PT_ESUDO only when it is not root)
export PT_ESUDO=""
export PIXELTETHER_CONF_DIR="$APP_DIR/conf"
export PYTHONDONTWRITEBYTECODE=1
if command -v python3 >/dev/null 2>&1; then
    python3 "$APP_DIR/pixeltether.py" 2>>"$APP_DIR/error.log"
else
    echo 'python3 not available' >>"$APP_DIR/error.log"
fi
