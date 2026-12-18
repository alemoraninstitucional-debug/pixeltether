#!/usr/bin/env python3
"""Generate a tiny PS-EXE homebrew for the PS1 lockstep link tests: gen_psx_exe.py <out.exe> [variant]

No MIPS toolchain is needed: the program is assembled here (a dozen R3000 opcodes). It runs under the HLE BIOS
(no copyrighted BIOS file in the tests): it calls BIOS B(0x12) InitPAD and B(0x13) StartPAD, then loops forever,
each iteration folding the two pad buffers (filled by the HLE BIOS on every vertical blank from the libretro
input) and a counter into RAM at 0x80020100 (psxM offset 0x20100), laid out like the NES / SNES test ROMs:

  +0  u32  loop counter
  +4  u16  time counter (loop counter >> 11, about 17 per frame: grows with emulated time)
  +6  u8   pad 1: every button ever pressed (both pad bytes folded, active-low undone)
  +7  u8   pad 2: same
  +8  u32  running sum of pad 1 (16-bit pad word, every iteration)
  +12 u32  running sum of pad 2

variant "b" changes the program (an extra instruction in the loop) so the game file differs (different-game test).
The loop contains no timing source other than the emulator itself, so two consoles that start from the same state
and get the same pads stay bit-identical; any pad or timing divergence changes the RAM words above."""
import struct
import sys

ZERO, A0, A1, A2, A3, T0, T1, T2, T3, T4, T5, T6, S0, S1, S2 = 0, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 18


def i_(op, rs, rt, imm): return (op << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)
def r_(rs, rt, rd, sa, fn): return (rs << 21) | (rt << 16) | (rd << 11) | (sa << 6) | fn
def lui(rt, imm): return i_(0x0F, 0, rt, imm)
def ori(rt, rs, imm): return i_(0x0D, rs, rt, imm)
def andi(rt, rs, imm): return i_(0x0C, rs, rt, imm)
def addiu(rt, rs, imm): return i_(0x09, rs, rt, imm)
def lbu(rt, off, rs): return i_(0x24, rs, rt, off)
def lw(rt, off, rs): return i_(0x23, rs, rt, off)
def sb(rt, off, rs): return i_(0x28, rs, rt, off)
def sh(rt, off, rs): return i_(0x29, rs, rt, off)
def sw(rt, off, rs): return i_(0x2B, rs, rt, off)
def srl(rd, rt, sa): return r_(0, rt, rd, sa, 0x02)
def sll(rd, rt, sa): return r_(0, rt, rd, sa, 0x00)
def or_(rd, rs, rt): return r_(rs, rt, rd, 0, 0x25)
def nor(rd, rs, rt): return r_(rs, rt, rd, 0, 0x27)
def addu(rd, rs, rt): return r_(rs, rt, rd, 0, 0x21)
def bne(rs, rt, off): return i_(0x05, rs, rt, off)
def jalr(rs): return r_(rs, 0, 31, 0, 0x09)
NOP = 0


def build(variant):
    code = []
    e = code.append
    e(lui(S0, 0x8002))                 # s0 = 0x80020000: pad buffers (+0 pad 1, +0x40 pad 2), state at +0x100
    e(ori(S1, S0, 0x100))              # s1 = state block
    e(or_(A0, S0, ZERO)); e(addiu(A1, ZERO, 34))
    e(addiu(A2, S0, 0x40)); e(addiu(A3, ZERO, 34))
    e(ori(T2, ZERO, 0xB0)); e(jalr(T2)); e(ori(T1, ZERO, 0x12)); e(NOP)       # InitPAD(buf1, 34, buf2, 34)
    e(ori(T2, ZERO, 0xB0)); e(jalr(T2)); e(ori(T1, ZERO, 0x13)); e(NOP)       # StartPAD()
    e(or_(S2, ZERO, ZERO))
    top = len(code)
    e(addiu(S2, S2, 1)); e(sw(S2, 0, S1))
    e(srl(T0, S2, 11)); e(sh(T0, 4, S1))
    if variant == "b":
        e(addiu(T0, T0, 7))
    for base, flag, acc in ((0, 6, 8), (0x40, 7, 12)):
        # skip the pad until the BIOS has polled it once (id byte 0x41 = digital pad): InitPAD zeroed the buffer
        e(lbu(T1, base + 1, S0)); e(ori(T0, ZERO, 0x41)); e(NOP)
        skip = len(code)
        e(None); e(NOP)                                              # bne t1, t0, <end of this block>
        e(lbu(T1, base + 2, S0)); e(lbu(T2, base + 3, S0))
        e(nor(T1, T1, ZERO)); e(nor(T2, T2, ZERO))                  # buttons are active-low
        e(andi(T1, T1, 0xFF)); e(andi(T2, T2, 0xFF))
        e(or_(T3, T1, T2))
        e(lbu(T4, flag, S1)); e(NOP)
        e(or_(T4, T4, T3)); e(sb(T4, flag, S1))
        e(sll(T5, T2, 8)); e(or_(T5, T5, T1))
        e(lw(T6, acc, S1)); e(NOP)
        e(addu(T6, T6, T5)); e(sw(T6, acc, S1))
        code[skip] = i_(0x05, T1, T0, len(code) - (skip + 1))       # bne t1, t0, +n
    off = top - (len(code) + 1)
    e(i_(0x04, 0, 0, off)); e(NOP)                                   # beq zero, zero, top
    return code


def main():
    out = sys.argv[1]
    variant = sys.argv[2] if len(sys.argv) > 2 else "a"
    text = b"".join(struct.pack("<I", w & 0xFFFFFFFF) for w in build(variant))
    text += b"\0" * (-len(text) % 2048)
    load = 0x80010000
    hdr = bytearray(0x800)
    hdr[0:8] = b"PS-X EXE"
    struct.pack_into("<IIIIIIIIIIII", hdr, 8, 0, 0, load, 0, load, len(text), 0, 0, 0, 0, 0x801FFF00, 0)
    hdr[0x4C:0x4C + 55] = b"Sony Computer Entertainment Inc. for North America area"
    open(out, "wb").write(bytes(hdr) + text)


if __name__ == "__main__":
    main()
