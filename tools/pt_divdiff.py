#!/usr/bin/env python3
"""Compare the first-divergence dumps of two consoles (PixelTether gpSP).

Each console writes, on the first "divergence: gba N frame F" of a session,
<ROM folder>/pixeltether-logs/divergence/ with:
  info.txt                  what happened, which GBA this console plays
  gba<N>_vis_f<F>.bin       the GBA played on that console
  gba<N>_hid_f<F>.bin       its hidden copy of the other console's GBA
for F = the failing check and the check before it. A file is the gpSP state
document (BSON) followed by the cartridge save memory.

Usage: pt_divdiff.py <dump dir of console 1> <dump dir of console 2>

For every GBA and frame present on both consoles, the played copy on one
console is compared with the hidden copy on the other, section by section
(cpu, memory, sound, video, ... and save-memory). Standard library only.
"""
import os
import re
import struct
import sys

NAME = re.compile(r"^gba([01])_(vis|hid)_f(\d+)\.bin$")


def walk(buf, off, end, prefix, out):
    while off < end and buf[off] != 0:
        t = buf[off]
        off += 1
        z = buf.index(b"\0", off)
        key = buf[off:z].decode("latin-1")
        off = z + 1
        name = prefix + key
        if t in (3, 4):
            ln = struct.unpack_from("<I", buf, off)[0]
            walk(buf, off + 4, off + ln - 1, name + ".", out)
            off += ln
        elif t == 5:
            ln = struct.unpack_from("<I", buf, off)[0]
            out[name] = bytes(buf[off + 5:off + 5 + ln])
            off += 5 + ln
        elif t == 0x10:
            out[name] = struct.unpack_from("<I", buf, off)[0]
            off += 4
        elif t == 2:
            ln = struct.unpack_from("<I", buf, off)[0]
            out[name] = bytes(buf[off + 4:off + 4 + ln])
            off += 4 + ln
        elif t == 0x12:
            out[name] = struct.unpack_from("<Q", buf, off)[0]
            off += 8
        else:
            raise ValueError("unknown BSON type %d at %s" % (t, name))


def load(path):
    b = open(path, "rb").read()
    ln = struct.unpack_from("<I", b, 0)[0]
    fields = {}
    try:
        walk(b, 4, ln - 1, "", fields)
    except (ValueError, IndexError, struct.error) as e:
        # a damaged document: compare it as raw bytes instead
        fields = {"state-document(unparsable: %s)" % e: bytes(b[:ln])}
    fields["save-memory"] = b[ln:]
    return fields


def dumps(d):
    out = {}
    for f in os.listdir(d):
        m = NAME.match(f)
        if m:
            out[(int(m.group(1)), int(m.group(3)))] = (m.group(2), os.path.join(d, f))
    return out


def describe(a, b, limit=6):
    """Differences grouped by top-level section."""
    sections = {}
    for k in sorted(set(a) | set(b)):
        va, vb = a.get(k), b.get(k)
        if va == vb:
            continue
        sec = k.split(".")[0]
        if isinstance(va, bytes) and isinstance(vb, bytes):
            diffs = [i for i in range(min(len(va), len(vb))) if va[i] != vb[i]]
            extra = abs(len(va) - len(vb))
            line = "%s: %d bytes differ%s, first at %s" % (
                k, len(diffs), (", length %d vs %d" % (len(va), len(vb))) if extra else "",
                ", ".join("0x%x (%02x/%02x)" % (i, va[i], vb[i]) for i in diffs[:4]))
        else:
            line = "%s: %s != %s" % (k, va, vb)
        sections.setdefault(sec, []).append(line)
    all_secs = sorted({k.split(".")[0] for k in set(a) | set(b)})
    rows = []
    for sec in all_secs:
        lines = sections.get(sec)
        if not lines:
            rows.append("  %-12s equal" % sec)
        else:
            rows.append("  %-12s %d field(s) differ" % (sec, len(lines)))
            rows.extend("      " + ln for ln in lines[:limit])
            if len(lines) > limit:
                rows.append("      ... %d more" % (len(lines) - limit))
    return rows, len(sections)


def main(argv):
    if len(argv) != 3:
        print(__doc__.strip())
        return 2
    d1, d2 = argv[1], argv[2]
    for d in (d1, d2):
        info = os.path.join(d, "info.txt")
        print("== %s" % d)
        if os.path.exists(info):
            print("".join("   " + ln for ln in open(info, encoding="utf-8", errors="replace")))
    x, y = dumps(d1), dumps(d2)
    common = sorted(set(x) & set(y), key=lambda k: (k[1], k[0]))
    if not common:
        print("no GBA/frame present in both dumps")
        return 1
    worst = 0
    for gba, frame in common:
        (r1, p1), (r2, p2) = x[(gba, frame)], y[(gba, frame)]
        rows, n = describe(load(p1), load(p2))
        verdict = "IDENTICAL" if not n else "DIFFERENT in %d section(s)" % n
        print("== gba %d frame %d: console 1 %s vs console 2 %s: %s" % (gba, frame, r1, r2, verdict))
        if r1 == r2:
            print("   (both are the %s copy: unexpected, check the folders)" % r1)
        for r in rows:
            print(r)
        worst = max(worst, n)
    return 0 if worst == 0 else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
