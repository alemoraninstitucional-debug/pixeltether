p = '/root/gbl/v07/src/gpsp/twin_link.c'
s = open(p).read()
old = '    v = (e && *e) ? (uint64_t)strtoul(e, NULL, 10) * 1000u + 1 : TWIN_SPIN_NS_DEFAULT;\n'
new = ('    unsigned long us = (e && *e) ? strtoul(e, NULL, 10) : 0;\n'
       '    /* Below ~5 us the thread falls into futex sleeps every slice and CPU\n'
       '     * use goes UP (bench-spin.log: 1 us = 10x the CPU of 20 us). */\n'
       '    v = us ? (uint64_t)(us < 5 ? 5 : us) * 1000u : TWIN_SPIN_NS_DEFAULT;\n')
assert s.count(old) == 1
open(p, 'w').write(s.replace(old, new))
print('patched')
