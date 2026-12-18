#!/bin/bash
R=/opt/android-sdk/ndk/26.3.11579264/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf
for f in "$@"; do
  echo "== $f"
  $R -lW "$f" | grep -E 'LOAD|GNU_STACK'
  $R -d "$f" | grep -iE 'soname|needed|textrel|flags'
  $R --dyn-syms "$f" | grep -c ' retro_' | sed 's/^/retro_ exports: /'
done
