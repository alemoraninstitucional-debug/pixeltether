#!/bin/bash
cd /root/gbl/v07/src/gpsp
for f in libretro/replica_net.c libretro/libretro.c; do
  gcc -fsyntax-only -Wall -DGPSP_TWIN -I. -Ilibretro -Ilibretro/libretro-common/include "$f" 2>&1 | grep -E 'error|warning' | head -15
done
gcc -fsyntax-only -Wall -I/root/gbl/v07/src/gpsp/libretro/libretro-common/include /root/gbl/v07/tests/pt_duo.c 2>&1 | grep -E 'error|warning' | head
echo syntax-done
