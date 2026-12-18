#!/bin/bash
# QEMU sysroot per arch: glibc 2.28 (buster cross layout) by default.
cd ~/gbl/v07/tools
for f in *.sh; do
  [ "$f" = v07_qemu_sysroot.sh ] && continue
  sed -i -E \
    -e '/qemu-aarch64/ s#-L \$\{QEMU_SYSROOT:-/opt/pt-buster\}#-L ${QEMU_SYSROOT_ARM64:-/opt/pt-buster/usr/aarch64-linux-gnu}#g' \
    -e '/qemu-arm[^-]/ s#-L \$\{QEMU_SYSROOT:-/opt/pt-buster\}#-L ${QEMU_SYSROOT_ARMHF:-/opt/pt-buster/usr/arm-linux-gnueabihf}#g' "$f"
done
echo "left unresolved:"; grep -n 'QEMU_SYSROOT:-' *.sh | grep -v v07_qemu_sysroot
ls /opt/pt-buster/usr/aarch64-linux-gnu/lib/ld-linux-aarch64.so.1 /opt/pt-buster/usr/arm-linux-gnueabihf/lib/ld-linux-armhf.so.3
