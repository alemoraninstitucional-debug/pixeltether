#!/bin/bash
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec; S=$L/smaps; mkdir -p $S; rm -f $S/*
python3 $V/tools/patch_duo_smaps.py || exit 1
bash $V/tools/build_tests.sh > $L/build_tests4.log 2>&1; echo "build_tests exit=$?"
cd $B/tests
SMAPS_DIR=$S PROC=1 CYCLES=30 SCENARIO=cycles FRAMES=300 DRC=disabled timeout 1200 ./pt_duo_x86_64 $B/gpsp-x86_64/gpsp_libretro.so > $L/x86_cycles30.log 2>&1
grep RESULT $L/x86_cycles30.log
python3 - $S/smapsA_10.txt $S/smapsA_30.txt <<'P'
import sys, re
def load(p):
    out, cur = {}, None
    for ln in open(p):
        m = re.match(r'^([0-9a-f]+)-([0-9a-f]+) (\S+) \S+ \S+ \S+\s*(.*)$', ln)
        if m:
            name = m.group(4).strip() or '[anon]'
            size = (int(m.group(2), 16) - int(m.group(1), 16)) // 1024
            cur = name
            out.setdefault(name, [0, 0, 0]); out[name][0] += size; out[name][2] += 1
        elif ln.startswith('Rss:') and cur:
            out[cur][1] += int(ln.split()[1])
    return out
a, b = load(sys.argv[1]), load(sys.argv[2])
rows = []
for k in set(a) | set(b):
    va, vb = a.get(k, [0, 0, 0]), b.get(k, [0, 0, 0])
    rows.append((vb[1] - va[1], vb[0] - va[0], vb[2] - va[2], k))
for r in sorted(rows, reverse=True)[:10]:
    print("rss %+7d KiB  vsz %+8d KiB  maps %+4d  %s" % r)
P
