import sys
p = sys.argv[1]
b = bytearray(open(p, "rb").read())
b[0xB2] = 0x96
c = 0
for i in range(0xA0, 0xBD):
    c = (c - b[i]) & 0xFF
b[0xBD] = (c - 0x19) & 0xFF
open(p, "wb").write(b)
