#!/bin/bash
# Run every PixelTether test suite. Results go to logs/test_all/. Nothing here needs hardware;
# ARM results are QEMU user-mode. Usage: test_all.sh [quick]   (quick skips the long gpSP battery)
set -u
V=$(cd "$(dirname "$0")/.." && pwd)
L=$V/logs/test_all; mkdir -p "$L"
A=$V/src/app/pixeltether
st=0
step() { local n=$1; shift; "$@" > "$L/$n.log" 2>&1; local rc=$?
  # batteries that always exit 0 report failures in their lines: RESULT x=FAIL, exit=N, "M failed", FAILED
  # (unittest suites: the exit code decides; their logs show expected "backend exit=2" lines of error-path tests;
  #  status lines such as "hashes=378 failed=0" are not failures)
  if ! grep -qE '^Ran [0-9]+ tests' "$L/$n.log" &&      grep -qE '=FAIL|(^|[^a-z_])exit=[1-9]|(^|[ ,:])[1-9][0-9]* failed([^=]|$)|^FAILED|BUILD FAILED' "$L/$n.log"; then rc=1; fi
  echo "$n rc=$rc $(grep -E '^(Ran|OK|FAILED)|TOTAL' "$L/$n.log" | tail -5 | tr '
' ' ')"; [ $rc = 0 ] || st=1; }
step backend bash -c "cd $A/backend && python3 -m unittest discover -s tests -q"
step ui bash -c "cd $A && mkdir -p $V/tmp/t && PT_TEST_TMP=$V/tmp/t SDL_VIDEODRIVER=dummy python3 -m unittest discover -s tests -p 'test_ui_*.py'"
step gambatte bash "$V/tools/t_gambatte_all.sh" buster
if [ "${1:-}" != quick ]; then step gpsp bash "$V/tools/t_final_gpsp.sh"; fi
# gpSP between two different consoles (one factor differs at a time), first-divergence dump + core log, L2 toggle
step gpsp_asym bash "$V/tools/t_asym.sh" x86_64
step gpsp_divdump bash "$V/tools/t_divdump.sh" x86_64
step gpsp_l2 bash -c "cd $V/build/tests && SCENARIO=l2 DRC=enabled timeout 600 ./pt_duo_x86_64 ../gpsp-x86_64/gpsp_libretro.so"
# a 0.8.1 core links with a 0.8.0 core (build/ref-0.8.0: the v0.8.0 release cores; aarch64 = the release asset)
step gpsp_mixver bash "$V/tools/t_mixver.sh" x86_64 "$V/build/ref-0.8.0/gpsp-x86_64.so"
step gambatte_mixver bash "$V/tools/t_mixver_gambatte.sh" x86_64
if [ "${1:-}" != quick ]; then
  step gpsp_asym_arm64 bash "$V/tools/t_asym.sh" arm64
  step gpsp_divdump_arm64 bash "$V/tools/t_divdump.sh" arm64
  step gpsp_mixver_arm64 bash "$V/tools/t_mixver.sh" arm64 "$V/build/ref-0.8.0/gpsp-arm64.so"
  step gambatte_mixver_arm64 bash "$V/tools/t_mixver_gambatte.sh" arm64
  step gpsp_l2_arm64 bash -c "cd $V/build/tests && SCENARIO=l2 DRC=enabled timeout 900 qemu-aarch64 -L /opt/pt-buster/usr/aarch64-linux-gnu ./pt_duo_arm64 ../gpsp-arm64/gpsp_libretro.so"
fi
echo "test_all exit=$st"
exit $st
