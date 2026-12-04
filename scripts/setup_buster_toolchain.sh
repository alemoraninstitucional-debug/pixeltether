#!/bin/bash
# Reproducible old-glibc toolchain: Debian 10 "buster" (glibc 2.28, GCC 8.3) chroot with
# crossbuild-essential for arm64 and armhf. Cores built here run on any firmware with
# glibc >= 2.28 (see docs/research/FIRMWARE-ABI.md). Idempotent.
set -e
R=/opt/pt-buster
MIRROR=http://archive.debian.org/debian
if [ ! -x $R/usr/bin/apt-get ]; then
  apt-get install -y debootstrap debian-archive-keyring >/dev/null
  debootstrap --variant=minbase --keyring=/usr/share/keyrings/debian-archive-keyring.gpg \
    buster $R $MIRROR
fi
cat > $R/etc/apt/sources.list <<EOF
deb $MIRROR buster main
EOF
echo 'Acquire::Check-Valid-Until "false";' > $R/etc/apt/apt.conf.d/99archive
for m in proc sys dev; do mountpoint -q $R/$m || mount --bind /$m $R/$m; done
chroot $R dpkg --add-architecture arm64
chroot $R dpkg --add-architecture armhf
chroot $R apt-get update -q
chroot $R env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
  crossbuild-essential-arm64 crossbuild-essential-armhf make python3 ca-certificates file binutils
chroot $R aarch64-linux-gnu-gcc --version | head -1
chroot $R arm-linux-gnueabihf-gcc --version | head -1
chroot $R ldd --version | head -1
echo TOOLCHAIN_OK
