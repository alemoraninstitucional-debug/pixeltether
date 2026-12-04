"""pt_duo cycles: dump /proc/self/smaps of console A at cycle 10 and at the last cycle
(SMAPS_DIR) so the growing mappings can be identified."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'SMAPS_DIR' in s:
    print('already'); raise SystemExit
old = '      printf("cycle %d rssA=%ld pssA=%ld rssB=%ld pssB=%ld KiB\\n", c, r[0], q[0], r[1], q[1]);\n'
assert s.count(old) == 1
s = s.replace(old, old + r'''      if (getenv("SMAPS_DIR") && (c == 10 || c == n)) {
        char dst[512], cmd[700];
        snprintf(dst, sizeof(dst), "%s/smapsA_%d.txt", getenv("SMAPS_DIR"), c);
        snprintf(cmd, sizeof(cmd), "cat /proc/%d/smaps > %s", (int)getpid(), dst);
        if (system(cmd)) {}
      }
''')
open(p, 'w').write(s)
print('ok')
