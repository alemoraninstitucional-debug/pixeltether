p = '/root/gbl/v07/src/gpsp/twin_link.c'
s = open(p).read()
if 'U now=' not in s:
    s = s.replace('''  if (!tw.on)
    return false;
  tw.now += cycles;
''', '''  if (!tw.on)
    return false;
  if (tw_trace && tw_trace_n++ < 20000)
    fprintf(tw_trace, "U now=%llu +%u pc=%08x ex=%d vc=%d\\n", (unsigned long long)tw.now, cycles,
            reg[REG_PC], (int)execute_cycles, (int)video_count);
  tw.now += cycles;
''', 1)
    s = s.replace('''      } else if ((newval & 0x0080) && !(oldval & 0x0080)) {''', '''      } else if ((newval & 0x0080) && !(oldval & 0x0080)) {''')
    s = s.replace('''  tw.pend = true;
  tw.pend_at = tw.now;''', '''  tw.pend = true;
  tw.pend_at = tw.now;
  if (tw_trace)
    fprintf(tw_trace, "START now=%llu pc=%08x\\n", (unsigned long long)tw.now, reg[REG_PC]);''', 1)
    open(p, 'w').write(s)
    print('patched')
