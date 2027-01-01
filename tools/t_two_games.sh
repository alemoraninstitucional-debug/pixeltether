#!/bin/bash
# t_two_games.sh <n64 game> [psx game]: two games in one process, with the PC builds of the four N64 / PS1 cores (tools/build_ptvk.sh x86_64).
# A PS1 BIOS, if the game needs one: SYSDIR=<folder>. The game files are only read.
V=/root/gbl/v07; G=${1:?n64 game}; P=${2:-}; W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
gcc -O1 -Wall -I$V/src/gpsp/libretro/libretro-common/include -o $W/two $V/tests/ptvk/two_games.c -ldl || exit 1
one() { env ${3:-X=} SYSDIR=${SYSDIR:-$W} timeout 100 $W/two $V/build/ptvk-x86_64/$1_pixeltether_stock.so "$2" 150 > $W/$1.log 2>/dev/null; r=$?; grep "^game\|^two" $W/$1.log | sed "s/^/$1: /"; [ $r = 0 ] || touch $W/bad; }
one n64vk "$G" & one n64gl "$G" &
[ -z "$P" ] || { one psxvk "$P" PATH_ONLY=1 & one psxgl "$P" PATH_ONLY=1 & }
wait; [ ! -e $W/bad ] && echo "ALL PASS" || { echo FAIL; exit 1; }
