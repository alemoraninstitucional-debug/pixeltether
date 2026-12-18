import struct, sys
b = bytearray(open(sys.argv[1], "rb").read())
n = struct.unpack_from("<I", b, 4)[0]
ssz = struct.unpack_from("<I", b, 12)[0]
o = 12 + n * (4 + ssz)
ln = struct.unpack_from("<I", b, o)[0]
b[o + 4 + ln // 2] ^= 0x04          # one record flag inside the first transcript chunk
open(sys.argv[1] + ".bad", "wb").write(b)
