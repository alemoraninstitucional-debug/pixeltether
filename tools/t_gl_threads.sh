#!/bin/bash
# The OpenGL cores as a console runs them: the link core in front of the emulator, frames made ahead, the frontend drawing at the same time.
# The context must never be taken from the thread that is drawing (1.6.0 froze or crashed on every game on a RG34XX-SP). On the PC's Mesa.
V=/root/gbl/v07; B=${1:-$V/build/ptlock-x86_64}; w=$(mktemp -d); bad=0
gcc -O1 -w -rdynamic -I$V/src/ptvk/include -o $w/gl_threads $V/tests/ptvk/gl_threads.c -lEGL -lGLESv2 -ldl -lpthread || exit 1
one() { mkdir -p $w/$1$3$4; o=$(cd $w; env ${3:+THREADED=1} PTVK_TEST_AHEAD=$4 SYSD=$w/$1$3$4 timeout 100 $w/gl_threads $B/$1_pixeltether_libretro.so $B/roms/$2 300 2>&1); rc=$?
  lost=$(grep -c "context was lost" <<<"$o"); own=$(grep -c "context of our own" <<<"$o")
  if [ $rc = 0 ] && [ $lost = 0 ] && [ $own = 1 ] && grep -q "^END frames 300 .*glerr 0" <<<"$o" && grep -q CLEAN <<<"$o"; then echo "PASS $1 ${3:-same-thread} ahead=$4 $(grep ^END <<<"$o")"; else echo "FAIL $1 ${3:-same-thread} ahead=$4 rc=$rc lost=$lost own=$own"; fi; }
for c in "psxgl lock_test.exe" "n64gl lock_test.z64"; do for t in "" threaded; do for a in 0 1 2 3; do one $c "$t" $a & done; done; done | sort | tee $w/out
grep -q FAIL $w/out && bad=1; [ "$(wc -l < $w/out)" = 16 ] || bad=1; rm -rf $w; exit $bad
