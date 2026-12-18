#!/bin/bash
# Duo runs on the static-JIT ARM64 core under QEMU: engine per copy + result
B=~/gbl/v07/build
T=~/gbl/v07/tmp/pttrace
cd $B/tests
pass=0; fail=0
for i in $(seq 1 ${N:-5}); do
  rm -rf $T; mkdir -p $T
  PIXELTETHER_TRACE_DIR=$T PIXELTETHER_DEBUG=1 SCENARIO=${SC:-run} FRAMES=${FRAMES:-300} DRC=enabled timeout 900 \
    qemu-aarch64 -L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu} ./pt_duo_arm64 $B/gpsp-arm64s/gpsp_libretro.so > $T/../st.log 2>&1
  rc=$?
  eng=$(grep -h ATTACH $T/*.log | grep -o 'dynarec=[01]' | sort | uniq -c | tr -s ' ' | tr '\n' ';')
  echo "run $i rc=$rc engines:$eng $(grep -c 'install failed' $T/../st.log) install-failures; $(grep -o 'hashes=[0-9]*' $T/../st.log | tail -2 | tr '\n' ' ')"
  [ $rc = 0 ] && pass=$((pass+1)) || fail=$((fail+1))
done
echo "pass=$pass fail=$fail"
