/* PixelTether: hooks for the Game Boy Color infrared port (RP, FF56), GPLv2.
 *
 * All pointers are NULL unless the libretro frontend part (pt_directlink.cpp)
 * installs them; with NULL pointers the emulation is exactly upstream.
 *   read(v, cc, ds)  : CGB read of FF56; v = stored value; returns the value seen, or
 *                      0x100: run checkSerial(cc) (a cable request is waiting) and read again
 *   write(v, cc, ds) : after a CGB write of FF56 (v = stored value)
 *   tick(cc, ds)     : end of CPU::runFor and serial transfer starts (time update)
 *   rebase(dec)      : Memory::resetCounters subtracted dec from every cycle counter
 * cc is the CPU cycle counter (doubles its rate in CGB double speed: ds = 1). */
#ifndef PT_IR_HOOK_H
#define PT_IR_HOOK_H

namespace gambatte {

struct PtIrHooks {
	unsigned (*read)(unsigned value, unsigned long cc, bool ds);
	void (*write)(unsigned value, unsigned long cc, bool ds);
	void (*tick)(unsigned long cc, bool ds);
	void (*rebase)(unsigned long dec);
};

extern PtIrHooks pt_ir_hooks;

}

#endif
