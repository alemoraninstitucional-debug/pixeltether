#!/bin/bash
# Builds x86_64 + armhf cores and runs the duo scenarios on both.
G=~/gbl/v07/tools
bash $G/build_gpsp.sh x86_64 || exit 1
bash $G/build_gpsp.sh armhf || echo "armhf build failed"
bash $G/build_tests.sh > /dev/null 2>&1 || { echo "tests build failed"; bash $G/build_tests.sh 2>&1 | tail -5; }
echo "### x86_64 interpreter"
bash $G/t_duo_all.sh x86_64 disabled run menu reconnect nopeer 2>&1 | grep -E '^==|RESULT|exit='
if [ -f ~/gbl/v07/build/gpsp-armhf/gpsp_libretro.so ]; then
  echo "### armhf (QEMU) static checks"
  file ~/gbl/v07/build/gpsp-armhf/gpsp_libretro.so
  cd ~/gbl/v07/build/tests
  Q="qemu-arm -L ${QEMU_SYSROOT_ARMHF:-/opt/pt-buster/usr/arm-linux-gnueabihf}"
  for d in enabled disabled; do
    echo "-- armhf restore drc=$d"
    DRC=$d SERIAL=mul_generic WARM=600 FRAMES=300 $Q ./pt_restore_armhf ~/gbl/v07/build/gpsp-armhf/gpsp_libretro.so a/linkkeys_a.gba
  done
fi
