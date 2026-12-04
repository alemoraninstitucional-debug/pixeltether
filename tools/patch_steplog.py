import re, sys
p = '/root/gbl/v07/src/gpsp/libretro/replica_net.c'
s = open(p).read()
a = s.index('static bool run_session(void)')
b = s.index('/* ---- running', a)
body = s[a:b]
if 'step_fail' not in body:
    body = body.replace('return false;', 'return step_fail(__LINE__);')
    helper = ('static bool step_fail(int line)\n{\n  logf_("prepare step failed at line %d (hs=%d ws=%d st=%d rd=%d)", line,\n'
              '        rp.have_snapshot, rp.want_snapshot, pk.state, pk.ready);\n  return false;\n}\n\n')
    s = s[:a] + helper + body + s[b:]
    open(p, 'w').write(s)
    print('patched')
