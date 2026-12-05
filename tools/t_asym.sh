#!/bin/bash
# gpSP replica determinism across two DIFFERENT consoles: one factor differs between console A and B
# at a time (two cores, loopback). Each case must link and pass the state-hash checks (RESULT run=PASS).
# Field case behind it: "end_session: divergence: gba 1 frame 60" between an RG35XX-H (muOS) and an
# RG353V (dArkOS). Reproduced before the fix by: any non-blank save memory (.srm) and an option one
# frontend does not report (gpsp_sound_rate).
# Usage: t_asym.sh [x86_64|arm64]   (DRC=enabled|disabled, FRAMES=n)
ARCH=${1:-${ARCH:-x86_64}}
V=/root/gbl/v07; B=$V/build/tests; W=$V/tmp/asym-$ARCH
case $ARCH in
  x86_64) RUN=""; P=0 ;;
  arm64)  RUN="qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu"; P=1 ;;   # QEMU: one process per console
  *) echo "bad arch"; exit 2 ;;
esac
CORE=${CORE:-$V/build/gpsp-$ARCH/gpsp_libretro.so}
rm -rf $W; mkdir -p $W/biosA $W/none
python3 - "$V/src/gpsp/bios/open_gba_bios.bin" "$W" <<'EOF'
import os, sys, random
b = bytearray(open(sys.argv[1], "rb").read())
b[-1] ^= 0x5A                      # a different image that still loads as a BIOS: stands in for an official one
w = sys.argv[2]
open(w + "/biosA/gba_bios.bin", "wb").write(b)
r = random.Random(7)
open(w + "/srmA.srm", "wb").write(bytes(r.randrange(256) for _ in range(0x20000)))
open(w + "/blank.srm", "wb").write(b"\xff" * 0x20000)
EOF
cd $B
fail=0
one() {  # name, env...
  local name=$1; shift
  local o
  o=$(env -u PIXELTETHER_DEBUG "$@" PROC=${PROC:-$P} SCENARIO=run FRAMES=${FRAMES:-300} DRC=${DRC:-enabled} timeout 300 $RUN ./pt_duo_$ARCH $CORE 2>&1)
  echo "$o" > $W/$name.log
  local res; res=$(grep -o 'RESULT [a-z]*=[A-Z]*' <<<"$o" | tr '\n' ' ')
  if grep -q "RESULT run=PASS" <<<"$o"; then echo "ok:   $name: $res"
  else echo "FAIL: $name: $res $(grep -o 'reason=[^|]*' <<<"$o" | sort -u | tr '\n' ' ' | cut -c1-120)"; fail=1; fi
}
ROMS="ROM_A=a/savekeys_a.gba ROM_B=b/savekeys_b.gba"     # test ROM variant that reads the save memory
one baseline_linkkeys
one baseline_savekeys $ROMS
one srm_same_both $ROMS SRAM_A=$W/srmA.srm SRAM_B=$W/srmA.srm
one srm_A_only $ROMS SRAM_A=$W/srmA.srm
one srm_blank_both $ROMS SRAM_A=$W/blank.srm SRAM_B=$W/blank.srm
one bios_A_official_B_builtin $ROMS SYSDIR_A=$W/biosA BIOS_A=official SYSDIR_B=$W/none
one bios_A_official_B_auto $ROMS SYSDIR_A=$W/biosA BIOS_A=official SYSDIR_B=$W/none BIOS_B=auto
one bios_both_official $ROMS SYSDIR_A=$W/biosA BIOS_A=official SYSDIR_B=$W/biosA BIOS_B=official
one frameskip_auto_A $ROMS "OPTS_A=gpsp_frameskip=auto;gpsp_frameskip_threshold=33"
one frameskip_fixed_A $ROMS "OPTS_A=gpsp_frameskip=fixed_interval;gpsp_frameskip_interval=2"
one color_mixing_A $ROMS "OPTS_A=gpsp_color_correction=enabled;gpsp_frame_mixing=enabled"
one soundrate_A_32768 $ROMS "OPTS_A=gpsp_sound_rate=32768"
one soundrate_both_reported $ROMS "OPTS_A=gpsp_sound_rate=32768" "OPTS_B=gpsp_sound_rate=65536"
one rtc_system_clock_A $ROMS "OPTS_A=gpsp_rtc=enabled;gpsp_rtc_time_source=system"
one rtc_enabled_A $ROMS "OPTS_A=gpsp_rtc=enabled"
one sprite_limit_A $ROMS "OPTS_A=gpsp_sprlim=enabled"
one turbo_period_A $ROMS "OPTS_A=gpsp_turbo_period=8"
one boot_mode_A $ROMS "OPTS_A=gpsp_boot_mode=bios"
one all_at_once $ROMS SRAM_A=$W/srmA.srm SYSDIR_A=$W/biosA BIOS_A=official SYSDIR_B=$W/none \
    "OPTS_A=gpsp_sound_rate=32768;gpsp_frameskip=auto;gpsp_rtc_time_source=system;gpsp_color_correction=enabled"
echo "RESULT asym=$([ $fail = 0 ] && echo PASS || echo FAIL)"
exit $fail
