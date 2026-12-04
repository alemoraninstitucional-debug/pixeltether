#!/bin/bash
# v0.7 initial audit: reproduce each finding of the previous audit against the code/binaries.
set -u
[ -d ~/gbl/v07 ] || cp -a ~/gbl/v07 ~/gbl/v07
V=~/gbl/v07
cd $V
echo "### 1. GLIBC / GLIBCXX requirements of the packaged cores"
for f in build/gpsp-arm64/gpsp_libretro.so build/gpsp-armhf/gpsp_libretro.so \
         build/gambatte-arm64/gambatte_pixeltether_libretro.so build/gambatte-armhf/gambatte_pixeltether_libretro.so; do
  echo "== $f"
  objdump -T $f | grep -o 'GLIBC_[0-9.]*\|GLIBCXX_[0-9.]*\|CXXABI_[0-9.]*' | sort -uV | tail -4 | tr '\n' ' '; echo
  objdump -T $f | grep -E 'GLIBC_2\.(3[4-9])' | awk '{print $NF, $(NF-1)}' | head -8
  readelf -d $f | grep NEEDED | awk '{print $NF}' | tr '\n' ' '; echo
done
echo "### 2. RWX segments"
for f in build/gpsp-arm64/gpsp_libretro.so build/gpsp-armhf/gpsp_libretro.so; do
  echo "== $f"; readelf -lW $f | grep -E 'LOAD|GNU_STACK' ; done
echo "### 3. cores.py partition check"
grep -n -E "st_dev|partition|realpath|wrong_partition|samefile|mount" src/app/pixeltether/backend/cores.py | head -30
echo "### 4. diagnostics packet limit"
grep -rn -E "5000|5_000|MAX_PACKETS|max_packets|count.*>" src/app/pixeltether/backend/net_*.py src/app/pixeltether/backend/linkd.py src/app/pixeltether/backend/ptctl.py | head -15
echo "### 5. permissions"
grep -n -E "sudo|ESUDO|geteuid|euid|control.txt" src/app/pixeltether/backend/*.py | head -20
echo "### 6. input delay"
grep -rn -E "INPUT_DELAY|input_delay|DELAY_FRAMES|delay *= *2" src/gpsp/libretro/replica_net.c src/gpsp/libretro/*.h | head -10
echo "### 7. resync"
grep -n -i -E "resync|checkpoint" src/gpsp/libretro/replica_net.c | head -10
echo "### 8. memory check before start / free on end"
grep -n -E "MemAvailable|low_memory|memfd_create|munmap|close\(" src/gpsp/libretro/replica_net.c | head -20
echo "### 9. retro_serialize / cheat / reset exposure"
grep -n -E "^(bool|void|size_t) retro_(serialize|unserialize|serialize_size|reset|cheat_set|cheat_reset)" src/gpsp/libretro/libretro.c
grep -n -E "FASTFORWARDING_OVERRIDE|THROTTLE_STATE" src/gpsp/libretro/libretro.c | head
echo "### 10. upstream bases"
cd $V/src/gpsp && git log --oneline | tail -4; cd $V/src/gambatte && git log --oneline | tail -2
echo "### toolchain"
aarch64-linux-gnu-gcc --version | head -1; arm-linux-gnueabihf-gcc --version | head -1; ldd --version | head -1
which zig clang 2>/dev/null; curl -sI https://archive.debian.org/debian/ | head -1; curl -sI https://ziglang.org | head -1
gh --version 2>/dev/null | head -1; gh auth status 2>&1 | head -3
