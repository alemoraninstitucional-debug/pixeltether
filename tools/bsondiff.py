#!/usr/bin/env python3
"""Compare two gpSP BSON savestates and print the keys whose values differ."""
import struct, sys

def walk(buf, off, end, prefix, out):
    while off < end and buf[off] != 0:
        t = buf[off]; off += 1
        z = buf.index(b"\0", off); key = buf[off:z].decode(); off = z + 1
        name = prefix + key
        if t in (3, 4):
            ln = struct.unpack_from("<I", buf, off)[0]
            walk(buf, off + 4, off + ln - 1, name + ".", out); off += ln
        elif t == 5:
            ln = struct.unpack_from("<I", buf, off)[0]
            out[name] = bytes(buf[off + 5:off + 5 + ln]); off += 5 + ln
        elif t == 0x10:
            out[name] = struct.unpack_from("<I", buf, off)[0]; off += 4
        else:
            raise SystemExit(f"unknown type {t} at {name}")

def load(p):
    b = open(p, "rb").read()
    ln = struct.unpack_from("<I", b, 0)[0]
    d = {}
    walk(b, 4, ln - 1, "", d)
    return d

a, b = load(sys.argv[1]), load(sys.argv[2])
for k in sorted(set(a) | set(b)):
    if a.get(k) != b.get(k):
        va, vb = a.get(k), b.get(k)
        if isinstance(va, bytes) and isinstance(vb, bytes):
            diffs = [i for i in range(min(len(va), len(vb))) if va[i] != vb[i]]
            print(f"{k}: {len(diffs)} bytes differ, first at {diffs[:8]}")
        else:
            print(f"{k}: {va} != {vb}")
