#!/bin/bash
# t_corename.sh: library_name (own pixeltether file vs replaced stock file) + save continuity, gpSP and Gambatte (x86_64).
V=/root/gbl/v07; B=$V/build/tests; W=$V/tmp/corename
[ -x $B/core_name_x86_64 ] || { echo "missing $B/core_name_x86_64 (run tools/build_tests.sh x86_64)"; exit 2; }
rc=0
$B/core_name_x86_64 gpsp $V/build/gpsp-x86_64/gpsp_libretro.so $B/linktest_40.gba $W/gpsp || rc=1
$B/core_name_x86_64 gambatte $V/build/gambatte-x86_64/gambatte_pixeltether_libretro.so $B/linktest_40.gba $W/gambatte || rc=1
exit $rc
