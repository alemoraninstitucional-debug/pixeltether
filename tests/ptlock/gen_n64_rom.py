#!/usr/bin/env python3
"""Generate a tiny Nintendo 64 homebrew ROM (.z64) for the N64 lockstep link tests: gen_n64_rom.py <out.z64> [variant]

No MIPS toolchain is needed: the program is assembled here (about 90 R4300 opcodes, labels resolved below). It is the
IPL3 area itself (ROM offset 0x40..0x1000): Mupen64Plus' HLE PIF copies it to SP DMEM and starts at 0xA4000040, so the
program never needs a loader, a libdragon or any copyrighted boot code. It uses only the RCP registers through KSEG1:

  * sets up the VI (NTSC 320x240, 16 bpp, a black frame buffer at RDRAM 0x100000) so that every emulated frame ends with
    a vertical-retrace interrupt;
  * per frame: waits for the VI interrupt flag in MI_INTR (interrupts stay disabled in the CPU: the flag is polled),
    acknowledges it, reads the four controllers through the PIF (SI DMA write of a "read buttons" command block, DMA
    read of the answer) and folds them into RDRAM, which the tests read through RETRO_MEMORY_SYSTEM_RAM.

State block at RDRAM 0x100 (the core keeps RDRAM as 32-bit host-order words, so every field is one whole word):

  +0   u32  frame counter
  +4   u32  bits 0..15 frame counter, 16..23 every button player 1 ever pressed (16-bit button word folded to 8 bits),
            24..31 the same for player 2          (so a little-endian host reads: +4 u16 counter, +6 u8 p1, +7 u8 p2)
  +8   u32  running sum of the 32-bit controller words of player 1 (buttons<<16 | stick x<<8 | stick y)
  +12  u32  the same for player 2
  +16  u32  the same for player 3
  +20  u32  the same for player 4
  +24  u32  bits 0..7 buttons ever pressed player 3, 8..15 player 4

A controller that is not present reads as 0. Variant "b" adds one instruction to the frame loop (a different game file).
The loop reads no clock: two cores that start from the same state and get the same pads stay bit-identical; any pad,
timing or emulation divergence changes the words above (and the savestate hash)."""
import struct
import sys

ZERO, T0, T1, T2, T3, T4, T5, T6, T7, S0, S1, S2, S3, S4, S5, S6, T8, T9 = 0, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 24, 25


def i_(op, rs, rt, imm): return (op << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)
def r_(rs, rt, rd, sa, fn): return (rs << 21) | (rt << 16) | (rd << 11) | (sa << 6) | fn
def lui(rt, imm): return i_(0x0F, 0, rt, imm)
def ori(rt, rs, imm): return i_(0x0D, rs, rt, imm)
def andi(rt, rs, imm): return i_(0x0C, rs, rt, imm)
def addiu(rt, rs, imm): return i_(0x09, rs, rt, imm)
def lw(rt, off, rs): return i_(0x23, rs, rt, off)
def sw(rt, off, rs): return i_(0x2B, rs, rt, off)
def srl(rd, rt, sa): return r_(0, rt, rd, sa, 0x02)
def sll(rd, rt, sa): return r_(0, rt, rd, sa, 0x00)
def or_(rd, rs, rt): return r_(rs, rt, rd, 0, 0x25)
def and_(rd, rs, rt): return r_(rs, rt, rd, 0, 0x24)
def addu(rd, rs, rt): return r_(rs, rt, rd, 0, 0x21)
NOP = 0


class Asm:
    def __init__(self):
        self.code = []
        self.labels = {}
        self.fix = []

    def e(self, w): self.code.append(w)
    def label(self, n): self.labels[n] = len(self.code)
    def li(self, rt, v):
        v &= 0xFFFFFFFF
        if v >> 16:
            self.e(lui(rt, v >> 16))
            if v & 0xFFFF: self.e(ori(rt, rt, v & 0xFFFF))
        else:
            self.e(ori(rt, ZERO, v))
    def branch(self, op, rs, rt, name):
        self.fix.append((len(self.code), name, op, rs, rt))
        self.e(0)
        self.e(NOP)
    def beq(self, rs, rt, name): self.branch(0x04, rs, rt, name)
    def bne(self, rs, rt, name): self.branch(0x05, rs, rt, name)
    def resolve(self):
        for at, name, op, rs, rt in self.fix:
            self.code[at] = i_(op, rs, rt, self.labels[name] - (at + 1))
        return self.code


def build(variant):
    a = Asm()
    e = a.e
    a.li(S0, 0xA0000100)      # state block (KSEG1 -> RDRAM 0x100)
    a.li(S1, 0xA4300000)      # MI (MI_INTR at +8: bit 1 = SI, bit 3 = VI)
    a.li(S2, 0xA4400000)      # VI
    a.li(S3, 0xA4800000)      # SI
    a.li(S5, 0xA0000200)      # PIF command block (out)
    a.li(S6, 0xA0000300)      # PIF answer (in)
    # PIF command block: 4 x { 0xFF (no-op), 1 byte to send, 4 to read, command 1 = read buttons, 4 answer bytes }, 0xFE end, run flag
    a.li(T0, 0xFF010401); a.li(T1, 0xFFFFFFFF)
    for c in range(4):
        e(sw(T0, 8 * c, S5)); e(sw(T1, 8 * c + 4, S5))
    a.li(T0, 0xFE000000); e(sw(T0, 32, S5))
    for k in range(9, 15): e(sw(ZERO, 4 * k, S5))
    e(ori(T0, ZERO, 1)); e(sw(T0, 60, S5))
    # VI: NTSC 320x240, 16 bpp (the values libdragon uses)
    for off, val in ((0x00, 0x3002), (0x04, 0x100000), (0x08, 320), (0x0C, 2), (0x10, 0), (0x14, 0x03E52239), (0x18, 0x20D),
                     (0x1C, 0x00000C15), (0x20, 0x0C150C15), (0x24, 0x006C02EC), (0x28, 0x002501FF), (0x2C, 0x000E0204),
                     (0x30, 0x200), (0x34, 0x400)):
        a.li(T0, val); e(sw(T0, off, S2))
    for off in (0, 4, 8, 12, 16, 20, 24): e(sw(ZERO, off, S0))
    a.label("frame")
    a.label("wait_vi")
    e(lw(T0, 8, S1)); e(andi(T0, T0, 8)); a.beq(T0, ZERO, "wait_vi")
    e(sw(ZERO, 0x10, S2))                       # acknowledge the VI interrupt (any write to VI_CURRENT)
    # SI DMA write: the command block goes to the PIF and is executed there
    e(ori(T0, ZERO, 0x200)); e(sw(T0, 0, S3))
    a.li(T1, 0x1FC007C0); e(sw(T1, 0x10, S3))
    a.label("wait_si1")
    e(lw(T0, 8, S1)); e(andi(T0, T0, 2)); a.beq(T0, ZERO, "wait_si1")
    e(sw(ZERO, 0x18, S3))                       # acknowledge the SI interrupt
    # SI DMA read: the answers come back to RDRAM
    e(ori(T0, ZERO, 0x300)); e(sw(T0, 0, S3)); e(sw(T1, 4, S3))
    a.label("wait_si2")
    e(lw(T0, 8, S1)); e(andi(T0, T0, 2)); a.beq(T0, ZERO, "wait_si2")
    e(sw(ZERO, 0x18, S3))
    if variant == "b":
        e(addiu(T0, T0, 7))
    # frame counter and the two flag words
    e(lw(S4, 0, S0)); e(addiu(S4, S4, 1)); e(sw(S4, 0, S0))
    e(lw(T8, 4, S0)); e(lui(T7, 0xFFFF)); e(and_(T8, T8, T7))      # keep the flag bytes (16..31), the counter half is rewritten
    e(lw(T9, 24, S0))
    for c in range(4):
        a.li(T4, 0)
        e(lw(T0, 8 * c, S6))                    # FF, tx, rx, cmd: rx bit 7 set = no controller
        e(srl(T1, T0, 8)); e(andi(T1, T1, 0x80))
        e(lw(T2, 8 * c + 4, S6))                # buttons hi, lo, stick x, stick y
        a.bne(T1, ZERO, f"absent{c}")
        e(or_(T4, T2, ZERO))
        a.label(f"absent{c}")
        # t4 = the controller word, or 0 when the controller is absent
        # sum[c] += t4
        e(lw(T5, 8 + 4 * c, S0)); e(addu(T5, T5, T4)); e(sw(T5, 8 + 4 * c, S0))
        # every button ever pressed: fold the 16-bit button word to 8 bits
        e(srl(T5, T4, 24)); e(srl(T6, T4, 16)); e(or_(T5, T5, T6)); e(andi(T5, T5, 0xFF))
        if c < 2:
            e(sll(T5, T5, 16 + 8 * c)); e(or_(T8, T8, T5))
        else:
            e(sll(T5, T5, 8 * (c - 2))); e(or_(T9, T9, T5))
    e(andi(T6, S4, 0xFFFF)); e(or_(T8, T8, T6)); e(sw(T8, 4, S0)); e(sw(T9, 24, S0))
    a.beq(ZERO, ZERO, "frame")
    return a.resolve()


def main():
    out = sys.argv[1]
    variant = sys.argv[2] if len(sys.argv) > 2 else "a"
    code = build(variant)
    text = b"".join(struct.pack(">I", w & 0xFFFFFFFF) for w in code)
    assert 0x40 + len(text) <= 0x1000, len(text)
    rom = bytearray(0x100000)
    struct.pack_into(">IIII", rom, 0, 0x80371240, 0x0000000F, 0x80000400, 0x00001444)   # magic, clock, entry point, release
    name = b"PixelTether lock test"
    rom[0x20:0x20 + len(name)] = name
    rom[0x3B:0x3F] = b"NPTE"                      # category, id 'PT', country (USA)
    rom[0x40:0x40 + len(text)] = text
    # the "entry point" code the real IPL3 would jump to: never reached (the program above loops forever)
    open(out, "wb").write(bytes(rom))


if __name__ == "__main__":
    main()
