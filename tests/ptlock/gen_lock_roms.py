#!/usr/bin/env python3
"""Homebrew test ROMs for the PixelTether lockstep link cores (generated here, no third-party data).

NES (NROM, battery SRAM) and SNES (LoROM, battery SRAM). Every frame (NMI) both read the two pads and keep:
  RAM 0x10/0x11  last pad 1 / pad 2 (NES: shifted bytes; SNES: unused)
  RAM 0x12/0x13  8-bit sums of pad 1 / pad 2
  RAM 0x14/0x15  16-bit frame counter (also written to save RAM bytes 0/1)
  RAM 0x16/0x17  OR of every pad 1 / pad 2 byte seen (SNES: 0x16..0x19 = OR of $4218..$421B)
Usage: gen_lock_roms.py <out dir>  ->  lock_test.nes, lock_test_b.nes (one byte differs), lock_test.sfc
"""
import os
import sys


class Asm:
    def __init__(self, org):
        self.org, self.b, self.labels, self.fix = org, bytearray(), {}, []

    def pc(self):
        return self.org + len(self.b)

    def label(self, n):
        self.labels[n] = self.pc()

    def emit(self, *xs):
        for x in xs:
            if isinstance(x, str):            # branch target (8-bit relative)
                self.fix.append((len(self.b), x, "rel"))
                self.b.append(0)
            else:
                self.b.append(x & 0xFF)

    def abs16(self, op, n):                  # opcode + 16-bit address of a label
        self.b.append(op)
        self.fix.append((len(self.b), n, "abs"))
        self.b += b"\0\0"

    def done(self):
        for at, n, kind in self.fix:
            t = self.labels[n]
            if kind == "rel":
                d = t - (self.org + at + 1)
                assert -128 <= d <= 127, n
                self.b[at] = d & 0xFF
            else:
                self.b[at], self.b[at + 1] = t & 0xFF, t >> 8
        return bytes(self.b)


def nes(tag):
    a = Asm(0xC000)
    a.label("reset")
    a.emit(0x78, 0xD8, 0xA2, 0xFF, 0x9A, 0xA9, 0x00, 0x8D, 0x00, 0x20, 0x8D, 0x01, 0x20)
    a.label("vw1"); a.emit(0x2C, 0x02, 0x20, 0x10, "vw1")
    a.label("vw2"); a.emit(0x2C, 0x02, 0x20, 0x10, "vw2")
    a.emit(0xA9, 0x80, 0x8D, 0x00, 0x20)
    a.label("loop"); a.abs16(0x4C, "loop")
    a.label("nmi")
    a.emit(0x48, 0x8A, 0x48)
    a.emit(0xA9, 0x01, 0x8D, 0x16, 0x40, 0xA9, 0x00, 0x8D, 0x16, 0x40, 0xA2, 0x08)
    a.label("rd")
    a.emit(0xAD, 0x16, 0x40, 0x4A, 0x26, 0x10, 0xAD, 0x17, 0x40, 0x4A, 0x26, 0x11, 0xCA, 0xD0, "rd")
    a.emit(0xA5, 0x10, 0x18, 0x65, 0x12, 0x85, 0x12)
    a.emit(0xA5, 0x11, 0x18, 0x65, 0x13, 0x85, 0x13)
    a.emit(0xA5, 0x10, 0x05, 0x16, 0x85, 0x16)
    a.emit(0xA5, 0x11, 0x05, 0x17, 0x85, 0x17)
    a.emit(0xE6, 0x14, 0xD0, "noc")
    a.emit(0xE6, 0x15)
    a.label("noc")
    a.emit(0xA5, 0x14, 0x8D, 0x00, 0x60, 0xA5, 0x15, 0x8D, 0x01, 0x60)
    a.emit(0x68, 0xAA, 0x68, 0x40)
    a.label("irq"); a.emit(0x40)
    code = a.done()
    prg = bytearray(b"\xFF" * 0x4000)
    prg[:len(code)] = code
    prg[0x3000] = tag
    for off, n in ((0x3FFA, "nmi"), (0x3FFC, "reset"), (0x3FFE, "irq")):
        prg[off], prg[off + 1] = a.labels[n] & 0xFF, a.labels[n] >> 8
    hdr = b"NES\x1a" + bytes([1, 1, 0x02, 0x00]) + b"\0" * 8
    return hdr + bytes(prg) + b"\0" * 0x2000


def snes():
    a = Asm(0x8000)
    a.label("reset")
    a.emit(0x78, 0x18, 0xFB, 0xA2, 0xFF, 0x9A)
    a.emit(0xA9, 0x0F, 0x8D, 0x00, 0x21)          # INIDISP
    a.emit(0xA9, 0x81, 0x8D, 0x00, 0x42)          # NMI + auto joypad read
    a.label("loop"); a.emit(0x80, "loop")
    a.label("nmi")
    a.emit(0x48, 0xAD, 0x10, 0x42)
    a.label("wj"); a.emit(0xAD, 0x12, 0x42, 0x29, 0x01, 0xD0, "wj")
    for i, reg in enumerate((0x18, 0x19, 0x1A, 0x1B)):
        a.emit(0xAD, reg, 0x42, 0x05, 0x16 + i, 0x85, 0x16 + i)
    a.emit(0xAD, 0x18, 0x42, 0x18, 0x65, 0x12, 0x85, 0x12)
    a.emit(0xAD, 0x1A, 0x42, 0x18, 0x65, 0x13, 0x85, 0x13)
    a.emit(0xE6, 0x14, 0xD0, "noc")
    a.emit(0xE6, 0x15)
    a.label("noc")
    a.emit(0xA5, 0x14, 0x8F, 0x00, 0x00, 0x70, 0xA5, 0x15, 0x8F, 0x01, 0x00, 0x70)
    a.emit(0x68, 0x40)
    a.label("irq"); a.emit(0x40)
    code = a.done()
    rom = bytearray(b"\xFF" * 0x8000)
    rom[:len(code)] = code
    title = b"PIXELTETHER LOCKTEST "
    rom[0x7FC0:0x7FC0 + 21] = title
    rom[0x7FD5], rom[0x7FD6], rom[0x7FD7], rom[0x7FD8] = 0x20, 0x02, 0x08, 0x01
    rom[0x7FD9], rom[0x7FDA], rom[0x7FDB] = 0x01, 0x00, 0x00
    for off in range(0x7FE0, 0x8000, 2):          # every vector -> irq (RTI)
        rom[off], rom[off + 1] = a.labels["irq"] & 0xFF, a.labels["irq"] >> 8
    for off, n in ((0x7FEA, "nmi"), (0x7FFC, "reset")):
        rom[off], rom[off + 1] = a.labels[n] & 0xFF, a.labels[n] >> 8
    rom[0x7FDC:0x7FE0] = b"\xFF\xFF\x00\x00"
    s = sum(rom) & 0xFFFF
    rom[0x7FDC], rom[0x7FDD] = (s ^ 0xFFFF) & 0xFF, (s ^ 0xFFFF) >> 8
    rom[0x7FDE], rom[0x7FDF] = s & 0xFF, s >> 8
    return bytes(rom)


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    for name, data in (("lock_test.nes", nes(0x11)), ("lock_test_b.nes", nes(0x22)), ("lock_test.sfc", snes())):
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
    print("ok")


if __name__ == "__main__":
    main()
