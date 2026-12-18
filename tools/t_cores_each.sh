#!/bin/bash
# per-module counts for the cores workstream + cross-compile check of the probe
cd /root/gbl/v07 || exit 1
for cc in aarch64-linux-gnu-gcc arm-linux-gnueabihf-gcc gcc; do
  $cc -O2 -Wall -Werror -o tmp/pp src/probe/pt_probe.c -ldl
  echo "$cc rc=$?"
done
rm -f tmp/pp
cd src/app/pixeltether/backend/tests || exit 1
for f in test_cores_install test_cores_partition test_cores_flow test_cores_probe_real test_cores_package \
         test_firmware_detect test_protection_apply test_retroarch_detect; do
  printf '%s: ' "$f"
  python3 -m unittest "$f" 2>&1 | grep -E '^(Ran|OK|FAILED)' | tr '\n' ' '
  echo
done
