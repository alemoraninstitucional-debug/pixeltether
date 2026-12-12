#!/bin/bash
# build_pth.sh [x86_64|arm64]: pt_host library + tests into build/pt_host-<arch>/
set -e
V=/root/gbl/v07; P=$V/src/pt_host
arch=${1:-x86_64}
out=$V/build/pt_host-$arch; mkdir -p $out
cp $V/src/gpsp/pt_link_port.h $P/include/pt_link_port.h
cp $V/src/gpsp/libretro/pt_sha256.h $P/include/pt_sha256.h
cp $V/src/gpsp/libretro/libretro-common/include/libretro.h $P/include/libretro.h 2>/dev/null || \
  cp /opt/pt-buster/work/src/gpsp/libretro/libretro-common/include/libretro.h $P/include/libretro.h
CC=gcc; [ $arch = arm64 ] && CC=aarch64-linux-gnu-gcc
CF="-O2 -g -Wall -Wextra -Wno-unused-parameter -std=gnu11 -I$P/include -I$P/adapters/libretro -fPIC -DPTH_TEST_HOOKS"   # test hooks: PC test builds only
SRCS="$P/src/crypto.c $P/src/pair.c $P/src/proto.c $P/src/coro.c $P/src/coro_switch.S $P/src/linked.c"
[ -f $P/src/server.c ] && SRCS="$SRCS $P/src/server.c $P/src/trust.c $P/src/client.c"
SRCS="$SRCS $P/adapters/libretro/pth_libretro.c $P/adapters/libretro/pt_frontend.c $P/adapters/libretro/pt_netlink.c"
objs=""
for s in $SRCS; do o=$out/$(basename ${s%.*}).o; $CC $CF -c $s -o $o; objs="$objs $o"; done
ar rcs $out/libpt_host.a $objs
for t in $P/tests/*.c; do
  $CC $CF $t -o $out/$(basename ${t%.c}) $out/libpt_host.a -ldl -lpthread
done
ls $out
