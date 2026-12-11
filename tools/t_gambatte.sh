#!/bin/bash
# Run the Gambatte link scenarios.  Usage: [TOOLCHAIN=buster] t_gambatte.sh <x86_64|arm64|armhf> [scenario...]
# x86_64 = native; arm64/armhf = QEMU user-mode (qemu-aarch64 / qemu-arm).  All loopback (127.0.0.x).
# TOOLCHAIN=buster: tests the core built by `TOOLCHAIN=buster build_gambatte.sh` (build/gambatte-<arch>-buster),
#   the harness is compiled with the chroot's gcc 8 and QEMU runs it on the chroot's glibc 2.28 sysroot.
# Logs: logs/gambatte-v07-<scenario>-<arch>[-buster].log, summary logs/gambatte-v07-tests-<arch>[-buster].log
ARCH="${1:-x86_64}"; shift
TC="${TOOLCHAIN:-host}"
SUF=""; [ "$TC" = buster ] && SUF="-buster"
ROOT=/root/gbl/v07
T=$ROOT/tests/gambatte
W=$ROOT/tmp/gambatte-test-$ARCH$SUF
LOGS=$ROOT/logs
CORE=$ROOT/build/gambatte-$ARCH$SUF/gambatte_pixeltether_libretro.so
[ -n "${GB_CORE_A:-}" ] && CORE=$GB_CORE_A   # mixed versions (tools/t_mixver_gambatte.sh)
LT="${GB_LOGTAG:-}"
SCEN="${*:-link link_guestfirst stall nopeer notconn default_off manual auth badkey rawpeer protect throttle wire nosession l2 sameid ir}"
CHROOT=/opt/pt-buster
INC="-I$ROOT/src/gambatte/libgambatte/libretro-common/include -I$ROOT/src/gambatte/libgambatte/libretro"
case "$ARCH" in
  x86_64) PFX=""; RUN="" ;;
  arm64)  PFX="aarch64-linux-gnu-"; RUN="qemu-aarch64 -L /usr/aarch64-linux-gnu" ;;
  armhf)  PFX="arm-linux-gnueabihf-"; RUN="qemu-arm -L /usr/arm-linux-gnueabihf" ;;
  *) echo "bad arch"; exit 2 ;;
esac
if [ "$TC" = buster ]; then
  [ "$ARCH" = x86_64 ] && { echo "TOOLCHAIN=buster: arm64/armhf only"; exit 2; }
  RUN="${RUN/-L \/usr\//-L $CHROOT/usr/}"
fi
[ -f "$CORE" ] || { echo "missing $CORE (run the matching tools/build_gambatte.sh $ARCH first)"; exit 2; }
mkdir -p "$W" "$LOGS"
python3 "$T/gen_link_roms.py" "$W/roms" > /dev/null || exit 2
HLOG="$LOGS/gambatte-v07-harness-build-$ARCH$SUF.log"
if [ "$TC" = buster ]; then
  mountpoint -q "$CHROOT/work" || mount --bind "$ROOT" "$CHROOT/work" || { echo "cannot bind-mount $CHROOT/work"; exit 2; }
  CINC="-I/work/src/gambatte/libgambatte/libretro-common/include -I/work/src/gambatte/libgambatte/libretro"
  chroot "$CHROOT" /bin/bash -c "${PFX}gcc -std=gnu99 -O1 -Wall $CINC -o /work/tmp/gambatte-test-$ARCH$SUF/gb_duo /work/tests/gambatte/gb_duo.c -ldl" 2> "$HLOG" || { cat "$HLOG"; echo "HARNESS BUILD FAILED"; exit 2; }
else
  ${PFX}gcc -std=gnu99 -O1 -Wall $INC -o "$W/gb_duo" "$T/gb_duo.c" -ldl 2> "$HLOG" || { cat "$HLOG"; echo "HARNESS BUILD FAILED"; exit 2; }
fi
rc=0; tp=0; tf=0; BM=""
SUMLOG=$LOGS/gambatte-v07-tests-$ARCH$SUF$LT.log
: > "$SUMLOG"
for s in $SCEN; do
  out=$LOGS/gambatte-v07-$s-$ARCH$SUF$LT.log
  $RUN "$W/gb_duo" "$CORE" "$W/roms" "$LOGS" "v07-$ARCH$SUF" "$s" > "$out" 2>&1
  r=$?
  line=$(grep '^== .*passed' "$out" | tail -1)
  p=$(echo "$line" | sed -n 's/.*: \([0-9]*\) passed, \([0-9]*\) failed/\1/p'); f=$(echo "$line" | sed -n 's/.*: \([0-9]*\) passed, \([0-9]*\) failed/\2/p')
  [ -z "$p" ] && { p=0; f=1; }
  tp=$((tp+p)); tf=$((tf+f))
  echo "[$ARCH$SUF] $s: exit=$r $line" | tee -a "$SUMLOG"
  bm=$(grep '^RESULT ' "$out" | tr '\n' ' ')
  [ -n "$bm" ] && { echo "$bm" | tee -a "$SUMLOG"; BM="$BM | $bm"; }
  [ $r -ne 0 ] && rc=1
done
echo "[$ARCH$SUF] TOTAL: $tp passed, $tf failed$BM" | tee -a "$SUMLOG"
[ $rc -eq 0 ] && echo "TESTS OK ($ARCH$SUF)" || echo "TESTS FAILED ($ARCH$SUF)"
exit $rc
