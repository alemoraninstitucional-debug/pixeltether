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
  if grep -qE '=FAIL|exit=[1-9]|[1-9][0-9]* failed|^FAILED|BUILD FAILED' "$L/$n.log"; then rc=1; fi
  echo "$n rc=$rc $(grep -E '^(Ran|OK|FAILED)|TOTAL' "$L/$n.log" | tail -5 | tr '
' ' ')"; [ $rc = 0 ] || st=1; }
step backend bash -c "cd $A/backend && python3 -m unittest discover -s tests -q"
step ui bash -c "cd $A && mkdir -p $V/tmp/t && PT_TEST_TMP=$V/tmp/t SDL_VIDEODRIVER=dummy python3 -m unittest discover -s tests -p 'test_ui_*.py'"
step gambatte bash "$V/tools/t_gambatte_all.sh" buster
if [ "${1:-}" != quick ]; then step gpsp bash "$V/tools/t_final_gpsp.sh"; fi
echo "test_all exit=$st"
exit $st
