#!/bin/bash
cd ~/gbl/v07/src/gpsp/libretro
sed -n 405,425p libretro.c; echo ...; sed -n 722,740p libretro.c
echo "--- sha256 / status.json in replica"
grep -n -E "sha256|SHA256|status\.json|PIXELTETHER_STATUS|peer_ip|local_ip|getenv" replica_net.c | head -30
echo "--- gambatte status.json fields"
grep -n -E "status|peer|local_ip|getenv" ../../gambatte/libgambatte/libretro/pt_directlink.cpp | head -20
echo "--- status.json writer fields"
grep -n -E "\"(peer_ip|local_ip|iface|session|state|role|transport)\"" ../../app/pixeltether/backend/linkd.py ../../app/pixeltether/backend/contract.py | head -20
wc -l replica_net.c twin_host.c ../twin_link.c ../../app/pixeltether/backend/*.py ../../gambatte/libgambatte/libretro/pt_directlink.cpp ../../../INTERFACES.md
