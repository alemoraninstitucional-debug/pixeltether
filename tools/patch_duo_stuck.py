"""pt_duo cycles: when a reconnect fails, report whether each console's frame loop still runs."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'frames advancing' in s:
    print('already'); raise SystemExit
old = '        printf("cycle %d: no reconnect\\n", c);\n'
assert s.count(old) == 1, 'anchor'
s = s.replace(old, old + r'''        {
          uint32_t fa0 = D[0].frame, fb0 = D[1].frame;
          sleep(2);
          printf("cycle %d: frames advancing A=%u B=%u (A %u->%u, B %u->%u), B last msg: %s, B updated flag=%d\n",
                 c, D[0].frame - fa0, D[1].frame - fb0, fa0, D[0].frame, fb0, D[1].frame,
                 D[1].last_msg, D[1].updated);
        }
''')
open(p, 'w').write(s)
print('ok')
