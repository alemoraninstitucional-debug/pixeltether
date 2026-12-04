#!/bin/bash
set -e
cd ~/gbl/v07/src
for t in gpsp gambatte-libretro frontend muos-lanzadores; do
  rm -rf "up-$t"; mkdir -p "up-$t"
  tar -xzf ~/gbl/v05/fuentes/upstream/$t.tar.gz -C "up-$t"
done
for d in up-*; do echo "== $d"; ls "$d" | head; done
