#!/usr/bin/env python3
"""splice.py FILE START_MARK END_MARK NEWFILE: replace [start, end) with NEWFILE."""
import sys
path, start, end, new = sys.argv[1:5]
src = open(path, encoding="utf-8").read()
a = src.index(start)
b = src.index(end, a)
src = src[:a] + open(new, encoding="utf-8").read() + src[b:]
open(path, "w", encoding="utf-8", newline="\n").write(src)
print("spliced", a, b)
