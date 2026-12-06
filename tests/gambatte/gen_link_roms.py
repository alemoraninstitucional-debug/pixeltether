#!/usr/bin/env python3
"""Link-cable test ROM generator (public domain / CC0).

Emits two tiny 32 KiB DMG ROMs, written from scratch with a mini SM83
assembler (no rgbds, no boot ROM, no third-party code, no logo data):

  link_master.gb  internal clock (SC=0x81), one transfer per frame (VBlank)
  link_slave.gb   external clock (SC=0x80), re-armed after each transfer

Both ROMs are interrupt driven like real link-cable games: a VBlank ISR counts
frames and a serial ISR sets a flag; the main loop HALTs until the flag is set.
They never read SC/SB/IF while a transfer is in flight (Gambatte's network
serial path, like upstream, shifts SB incrementally on such reads).

Gambatte does not verify the cartridge logo; the header checksum is filled
anyway.  The ROMs only exist to exercise the Game Link serial port.

Protocol (idx cycles 0..0x7E, so 0xFF never appears as valid data and can
only mean "no cable / no peer"):
  master sends t = idx+1 (1..0x7F); slave pre-loads reply r = 0x80+idx.
  Master receives r; slave receives t.
  A mismatch is counted as "bad" and the receiver re-syncs idx from the data.
  A reply of 0xFF is counted as "none" (no peer) and idx does not advance.

WRAM log (read via retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM)):
  C000 role 'M' or 'S'      C001/C002 ok count (lo/hi, valid transfers)
  C003/C004 bad count       C005/C006 none count (master only: 0xFF replies)
  C007 last received byte   C008 last byte sent/preloaded
  C009/C00A running 16-bit sum of received bytes (valid ones)
  C00B idx                  C00C/C00D VBlank (frame) counter, counted by ISR  C00E serial-done flag
  C100..C1FF ring buffer: received byte of transfer number n at C100+(n&255)

Infrared pair (PixelTether gambatte 1.1.0, CGB only, RP register FF56):

  ir_tx.gbc  waits 30 frames with the port listening, then per round: LED on for
             ~640 cycles, off, polls for the answer pulse (timeout ~34000 cycles),
             waits for it to end, then one cable transfer as master (sends 0x11,
             expects 0x5A; serial interrupt + HALT, SC/SB/IF are not read in flight), then waits 2 frames.
  ir_rx.gbc  keeps the cable armed as slave (SB=0x5A), polls for light, waits for it to
             end, answers with a ~640 cycle pulse.

  WRAM: C000 role 'T' / 'X'; C001/C002 infrared rounds ok (tx: answer seen,
  rx: pulse received); C003/C004 tx: answer timeouts (C011/C012: those before
  the first answer, link and identity not up yet); C005/C006 tx: wait-for-dark
  timeouts; C007 tx: last cable byte received; C009/C00A tx: cable transfers that
  returned 0x5A; C00C/C00D frame counter.

Usage: gen_link_roms.py <outdir>
"""
import os
import sys


class Asm:
    def __init__(self, org):
        self.org = org
        self.code = bytearray()
        self.labels = {}
        self.fix = []  # (pos, kind, label)

    def here(self):
        return self.org + len(self.code)

    def label(self, n):
        assert n not in self.labels, n
        self.labels[n] = self.here()

    def b(self, *bs):
        self.code.extend(bs)

    # instructions (only those needed)
    def ld_a_n(self, n): self.b(0x3E, n)
    def ld_a_nn(self, a): self.b(0xFA, a & 255, a >> 8)
    def ld_nn_a(self, a): self.b(0xEA, a & 255, a >> 8)
    def ldh_n_a(self, n): self.b(0xE0, n)
    def ldh_a_n(self, n): self.b(0xF0, n)
    def ld_b_a(self): self.b(0x47)
    def ld_l_a(self): self.b(0x6F)
    def ld_h_n(self, n): self.b(0x26, n)
    def ld_hl_a(self): self.b(0x77)
    def inc_a(self): self.b(0x3C)
    def and_n(self, n): self.b(0xE6, n)
    def cp_n(self, n): self.b(0xFE, n)
    def cp_b(self): self.b(0xB8)
    def add_n(self, n): self.b(0xC6, n)
    def add_b(self): self.b(0x80)
    def sub_n(self, n): self.b(0xD6, n)
    def di(self): self.b(0xF3)
    def ld_sp(self, n): self.b(0x31, n & 255, n >> 8)
    def ei(self): self.b(0xFB)
    def halt(self): self.b(0x76)
    def nop(self): self.b(0x00)
    def reti(self): self.b(0xD9)
    def push_af(self): self.b(0xF5)
    def pop_af(self): self.b(0xF1)
    def xor_a(self): self.b(0xAF)
    def cp_b_(self): self.b(0xB8)
    def and_a(self): self.b(0xA7)
    def ld_b_n(self, n): self.b(0x06, n)
    def ld_c_n(self, n): self.b(0x0E, n)
    def dec_b(self): self.b(0x05)
    def dec_c(self): self.b(0x0D)

    def jr(self, cc, lbl):
        op = {"": 0x18, "nz": 0x20, "z": 0x28, "nc": 0x30, "c": 0x38}[cc]
        self.b(op, 0)
        self.fix.append((len(self.code) - 1, lbl))

    def jp(self, lbl):
        self.b(0xC3, 0, 0)
        self.fix.append((len(self.code) - 2, "abs:" + lbl))

    def resolve(self):
        for pos, lbl in self.fix:
            if lbl.startswith("abs:"):
                t = self.labels[lbl[4:]]
                self.code[pos], self.code[pos + 1] = t & 255, t >> 8
            else:
                t = self.labels[lbl]
                rel = t - (self.org + pos + 1)
                assert -128 <= rel <= 127, (lbl, rel)
                self.code[pos] = rel & 255
        return bytes(self.code)

    # macros
    def inc16(self, addr, tag):
        self.ld_a_nn(addr); self.inc_a(); self.ld_nn_a(addr)
        self.jr("nz", tag)
        self.ld_a_nn(addr + 1); self.inc_a(); self.ld_nn_a(addr + 1)
        self.label(tag)


R_ROLE, R_OKL, R_OKH, R_BADL, R_BADH, R_NONEL, R_NONEH = 0xC000, 0xC001, 0xC002, 0xC003, 0xC004, 0xC005, 0xC006
R_LAST, R_SENT, R_SUML, R_SUMH, R_IDX, R_FRL, R_FRH, R_FLAG, RING = 0xC007, 0xC008, 0xC009, 0xC00A, 0xC00B, 0xC00C, 0xC00D, 0xC00E, 0xC1
SB, SC, LY = 0x01, 0x02, 0x44


def prologue(a, role):
    a.di()
    a.ld_sp(0xFFFE)
    a.ld_a_n(0)
    for addr in range(0xC001, 0xC00F):
        a.ld_nn_a(addr)
    a.ld_a_n(ord(role))
    a.ld_nn_a(R_ROLE)
    a.ld_a_n(0x0A); a.ld_nn_a(0x0000) # MBC1: enable cartridge RAM (battery SRAM at A000)
    a.ld_a_n(0x09); a.ldh_n_a(0xFF)   # IE = VBlank | Serial
    a.xor_a(); a.ldh_n_a(0x0F)        # IF = 0
    a.ei()


def isrs(a):
    a.label("isr_vbl")
    a.push_af()
    a.inc16(R_FRL, "isrf")
    a.pop_af(); a.reti()
    a.label("isr_ser")
    a.push_af()
    a.ld_a_n(1); a.ld_nn_a(R_FLAG)
    a.pop_af(); a.reti()


def wait_serial(a, n):
    """HALT until the serial ISR set FLAG, then clear it (race free: di / check / ei+halt)."""
    a.label("ws" + n)
    a.di()
    a.ld_a_nn(R_FLAG); a.and_a(); a.jr("nz", "wg" + n)
    a.ei(); a.halt(); a.nop()
    a.jr("", "ws" + n)
    a.label("wg" + n)
    a.xor_a(); a.ld_nn_a(R_FLAG)
    a.ei()


def log_valid(a, n):
    """B holds the received byte: ring log, sum, ok++ (idx handled by caller)."""
    a.ld_h_n(RING)
    a.ld_a_nn(R_OKL)
    a.ld_l_a()
    # ring[ok_lo] = B
    a.b(0x78)            # ld a,b
    a.ld_hl_a()
    a.ld_a_nn(R_SUML); a.add_b(); a.ld_nn_a(R_SUML)
    a.jr("nc", "sumok" + n)
    a.ld_a_nn(R_SUMH); a.inc_a(); a.ld_nn_a(R_SUMH)
    a.label("sumok" + n)
    a.inc16(R_OKL, "okc" + n)
    # game save: mirror the valid-transfer count into battery SRAM (A000/A001)
    a.ld_a_nn(R_OKL); a.ld_nn_a(0xA000)
    a.ld_a_nn(R_OKH); a.ld_nn_a(0xA001)


def idx_advance(a, n):
    a.ld_a_nn(R_IDX); a.inc_a(); a.cp_n(0x7F)
    a.jr("nz", "ia" + n)
    a.ld_a_n(0)
    a.label("ia" + n)
    a.ld_nn_a(R_IDX)


def master():
    a = Asm(0x150)
    prologue(a, "M")
    a.label("frame")
    # one transfer per frame: wait until the VBlank ISR advanced the frame counter
    a.ld_a_nn(R_FRL); a.ld_b_a()
    a.label("fw")
    a.di()
    a.ld_a_nn(R_FRL); a.cp_b(); a.jr("nz", "fg")
    a.ei(); a.halt(); a.nop()
    a.jr("", "fw")
    a.label("fg")
    a.ei()
    a.ld_a_nn(R_IDX); a.inc_a(); a.ld_nn_a(R_SENT); a.ldh_n_a(SB)
    a.xor_a(); a.ld_nn_a(R_FLAG)
    a.ld_a_n(0x81); a.ldh_n_a(SC)
    wait_serial(a, "m")
    a.ldh_a_n(SB); a.ld_nn_a(R_LAST); a.ld_b_a()
    a.cp_n(0xFF); a.jr("z", "none")
    # expected reply = 0x80 + idx
    a.ld_a_nn(R_IDX); a.add_n(0x80); a.cp_b(); a.jr("nz", "bad")
    log_valid(a, "m")
    idx_advance(a, "m")
    a.jp("frame")
    a.label("bad")
    a.inc16(R_BADL, "badc")
    # resync idx from reply (valid replies are 0x80..0xFE)
    a.b(0x78); a.sub_n(0x80); a.and_n(0x7F); a.ld_nn_a(R_IDX)
    idx_advance(a, "mb")
    a.jp("frame")
    a.label("none")
    a.inc16(R_NONEL, "nonec")
    a.jp("frame")
    isrs(a)
    return a


def slave():
    a = Asm(0x150)
    prologue(a, "S")
    a.label("loop")
    a.ld_a_nn(R_IDX); a.add_n(0x80); a.ld_nn_a(R_SENT); a.ldh_n_a(SB)
    a.xor_a(); a.ld_nn_a(R_FLAG)
    a.ld_a_n(0x80); a.ldh_n_a(SC)
    wait_serial(a, "s")
    a.ldh_a_n(SB); a.ld_nn_a(R_LAST); a.ld_b_a()
    a.ld_a_nn(R_IDX); a.inc_a(); a.cp_b(); a.jr("nz", "bad")
    log_valid(a, "s")
    idx_advance(a, "s")
    a.jp("loop")
    a.label("bad")
    a.inc16(R_BADL, "badc")
    # resync: idx = t mod 0x7F
    a.b(0x78); a.cp_n(0x7F); a.jr("nz", "rs")
    a.ld_a_n(0)
    a.label("rs")
    a.and_n(0x7F); a.ld_nn_a(R_IDX)
    a.jp("loop")
    isrs(a)
    return a


RP = 0x56


def ir_pulse(a, n):
    """LED on for ~640 cycles (40 x 16), then off (port stays listening)."""
    a.ld_a_n(0xC1); a.ldh_n_a(RP)
    a.ld_b_n(40)
    a.label("pl" + n)
    a.dec_b(); a.jr("nz", "pl" + n)
    a.ld_a_n(0xC0); a.ldh_n_a(RP)


def wait_frames(a, count, n):
    a.ld_a_nn(R_FRL); a.add_n(count); a.ld_b_a()
    a.label("wf" + n)
    a.ld_a_nn(R_FRL); a.cp_b(); a.jr("nz", "wf" + n)


def ir_tx():
    a = Asm(0x150)
    prologue(a, "T")
    a.xor_a(); a.ld_nn_a(0xC010); a.ld_nn_a(0xC011); a.ld_nn_a(0xC012)
    a.ld_a_n(0xC0); a.ldh_n_a(RP)
    wait_frames(a, 30, "0")
    a.label("round")
    ir_pulse(a, "t")
    # poll for the answer: 3 x 256 iterations of ~44 cycles
    a.ld_b_n(3); a.ld_c_n(0)
    a.label("pa")
    a.ldh_a_n(RP); a.and_n(2); a.jr("z", "lit")
    a.dec_c(); a.jr("nz", "pa")
    a.dec_b(); a.jr("nz", "pa")
    a.inc16(R_BADL, "tob")
    a.jp("ser")
    a.label("lit")
    # first answer: keep the timeouts counted before it (link / identity not up yet)
    a.ld_a_nn(0xC010); a.and_a(); a.jr("nz", "fa")
    a.ld_a_n(1); a.ld_nn_a(0xC010)
    a.ld_a_nn(R_BADL); a.ld_nn_a(0xC011)
    a.ld_a_nn(R_BADH); a.ld_nn_a(0xC012)
    a.label("fa")
    a.inc16(R_OKL, "tok")
    a.ld_b_n(3); a.ld_c_n(0)
    a.label("pd")
    a.ldh_a_n(RP); a.and_n(2); a.jr("nz", "ser")
    a.dec_c(); a.jr("nz", "pd")
    a.dec_b(); a.jr("nz", "pd")
    a.inc16(R_NONEL, "tod")
    a.label("ser")
    a.xor_a(); a.ld_nn_a(R_FLAG)
    a.ld_a_n(0x11); a.ldh_n_a(SB)
    a.ld_a_n(0x81); a.ldh_n_a(SC)
    wait_serial(a, "t")
    a.ldh_a_n(SB); a.ld_nn_a(R_LAST)
    a.cp_n(0x5A); a.jr("nz", "sn")
    a.inc16(R_SUML, "sok")
    a.label("sn")
    wait_frames(a, 2, "1")
    a.jp("round")
    isrs(a)
    return a


def ir_rx():
    a = Asm(0x150)
    prologue(a, "X")
    a.ld_a_n(0xC0); a.ldh_n_a(RP)
    a.ld_a_n(1); a.ld_nn_a(R_FLAG)
    a.label("round")
    a.label("wl")
    # cable slave: (re)armed after each finished transfer (flag set by the serial ISR)
    a.ld_a_nn(R_FLAG); a.and_a(); a.jr("z", "armed")
    a.xor_a(); a.ld_nn_a(R_FLAG)
    a.ld_a_n(0x5A); a.ldh_n_a(SB)
    a.ld_a_n(0x80); a.ldh_n_a(SC)
    a.label("armed")
    a.ldh_a_n(RP); a.and_n(2); a.jr("nz", "wl")
    a.label("wd")
    a.ldh_a_n(RP); a.and_n(2); a.jr("z", "wd")
    ir_pulse(a, "r")
    a.inc16(R_OKL, "rok")
    a.jp("round")
    isrs(a)
    return a


def build_rom(a, title, cgb=False):
    rom = bytearray([0xFF] * 0x8000)
    rom[0x100:0x104] = bytes([0x00, 0xC3, 0x50, 0x01])      # nop; jp 0x150
    # 0x104..0x133 logo area left zero on purpose (not needed by Gambatte)
    rom[0x104:0x134] = bytes(0x30)
    t = title.encode("ascii")[:15]
    rom[0x134:0x134 + 16] = t.ljust(16, b"\0")
    rom[0x143] = 0xC0 if cgb else 0x00      # CGB only (infrared ROMs) / DMG
    rom[0x146] = 0x00
    rom[0x147] = 0x03      # MBC1 + RAM + BATTERY
    rom[0x148] = 0x00      # 32 KiB
    rom[0x149] = 0x02      # 8 KiB RAM (battery SRAM)
    rom[0x14A] = 0x01
    rom[0x14B] = 0x00
    rom[0x14C] = 0x00
    code = a.resolve()
    rom[0x150:0x150 + len(code)] = code
    for vec, lbl in ((0x40, "isr_vbl"), (0x58, "isr_ser")):   # jp isr
        t = a.labels[lbl]
        rom[vec:vec + 3] = bytes([0xC3, t & 255, t >> 8])
    chk = 0
    for i in range(0x134, 0x14D):
        chk = (chk - rom[i] - 1) & 0xFF
    rom[0x14D] = chk
    g = (sum(rom) - rom[0x14E] - rom[0x14F]) & 0xFFFF
    rom[0x14E], rom[0x14F] = g >> 8, g & 255
    return bytes(rom)


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(out, exist_ok=True)
    for name, asm, title in (("link_master.gb", master(), "PTLINK MASTER"),
                             ("link_slave.gb", slave(), "PTLINK SLAVE")):
        data = build_rom(asm, title)
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
        print("wrote %s (%d bytes, code %d bytes)" % (name, len(data), len(asm.code)))
    for name, asm, title in (("ir_tx.gbc", ir_tx(), "PTIR TX"), ("ir_rx.gbc", ir_rx(), "PTIR RX")):
        data = build_rom(asm, title, cgb=True)
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
        print("wrote %s (%d bytes, code %d bytes)" % (name, len(data), len(asm.code)))


if __name__ == "__main__":
    main()
