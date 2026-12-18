#!/bin/bash
cd ~/gbl/v07
sed -n 15,35p src/app/pixeltether/backend/cores.py
echo "--- packager core sources"
grep -n -E "gambatte|gpsp|build/" packaging/build_package.py | head -20
echo "--- gambatte option"
grep -n -i -E "direct link|gambatte_gb_link_mode|pixeltether" src/gambatte/libgambatte/libretro/libretro_core_options.h | head -12
ls build/gambatte-*/ build/gpsp-*/ 2>/dev/null
ls src/app/pixeltether/../ packaging/cores-info 2>/dev/null
