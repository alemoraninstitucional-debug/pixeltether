#!/bin/bash
cd ~/gbl/v07/src/gpsp
grep -o '"gpsp_[a-z_0-9]*"' libretro/libretro_core_options.h | sort -u | tr '\n' ' '; echo
grep -n "define GBA_STATE_MEM_SIZE" *.h
grep -n "ROM_TRANSLATION_CACHE_SIZE\|RAM_TRANSLATION_CACHE_SIZE" cpu.h | head
