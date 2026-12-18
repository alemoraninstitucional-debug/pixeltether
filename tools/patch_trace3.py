p = '/root/gbl/v07/src/gpsp/twin_link.c'
s = open(p).read()
if 'ATTACH side' not in s:
    s = s.replace('      tw_trace_n = 0;\n', '''      tw_trace_n = 0;
      if (tw_trace) {
        extern u8 *rom_translation_cache;
        extern u32 rom_cache_watermark;
        fprintf(tw_trace, "ATTACH side=%u dynarec=%d pc=%08x cpsr=%08x wm=%u\\n", side & 1,
                dynarec_enable, reg[REG_PC], reg[REG_CPSR], rom_cache_watermark);
      }
''', 1)
    open(p, 'w').write(s)
    print('patched')
