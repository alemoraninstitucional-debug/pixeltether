#!/bin/bash
for n in 2 4; do
  echo "== $n players, per-slot copies (Android load path)"
  bash /root/gbl/v07/tools/t_room.sh $n 600 /root/gbl/v07/tmp/room/cache --delay 2 --copies
done
