#!/bin/bash
# cross-ABI determinism: record on x86_64 (dynarec), replay with the arm64 core under QEMU (dynarec / interpreter)
V=/root/gbl/v07; T=$V/tmp/tx
bash $V/tools/build_gpsp.sh arm64 2>&1 | tail -1
bash $V/tools/build_pth.sh arm64 >/dev/null 2>&1 || { echo "pth arm64 build failed"; exit 1; }
for P in 2 4; do
  (cd $T && $V/build/pt_host-x86_64/tx_exact $V/build/gpsp-x86_64/gpsp_libretro.so $T/siomulti16.gba $P 300 --record $T/rec$P.bin | tail -1)
  (cd $T && timeout 900 qemu-aarch64 -L /usr/aarch64-linux-gnu $V/build/pt_host-arm64/tx_exact --replay $T/rec$P.bin \
     $V/build/gpsp-arm64/gpsp_libretro.so $T/siomulti16.gba 2>&1 | tail -2)
done
# a corrupted transcript must be detected
python3 - "$T/rec2.bin" <<'EOF'
import sys
b = bytearray(open(sys.argv[1], "rb").read())
b[12 + 4 + 2000 % 50] ^= 0x01            # flip a bit inside the first transcript chunk
open(sys.argv[1] + ".bad", "wb").write(b)
EOF
(cd $T && $V/build/pt_host-x86_64/tx_exact --replay $T/rec2.bin.bad $V/build/gpsp-x86_64/gpsp_libretro.so $T/siomulti16.gba | tail -1)
