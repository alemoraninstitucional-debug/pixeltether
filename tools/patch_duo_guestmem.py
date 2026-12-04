"""pt_duo: MEM=guest sums Rss/Pss over /proc/self/smaps. Under qemu-user that file is emulated and lists
only guest mappings, so the number excludes QEMU's own translator memory (VmRSS includes it)."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'MEM=guest' in s:
    print('already'); raise SystemExit
old = '''  *rss = *pss = -1;
  snprintf(path, sizeof(path), "/proc/%s/status", pid);
'''
assert s.count(old) == 1
s = s.replace(old, '''  *rss = *pss = -1;
  const char *mm = getenv("MEM");
  if (mm && !strcmp(mm, "guest") && !strcmp(pid, "self")) {  /* MEM=guest: guest-only under qemu-user */
    FILE *g = fopen("/proc/self/smaps", "r");
    if (g) {
      long r = 0, q = 0;
      while (fgets(line, sizeof(line), g)) {
        if (!strncmp(line, "Rss:", 4)) r += atol(line + 4);
        else if (!strncmp(line, "Pss:", 4)) q += atol(line + 4);
      }
      fclose(g);
      *rss = r; *pss = q;
      return;
    }
  }
  snprintf(path, sizeof(path), "/proc/%s/status", pid);
''')
open(p, 'w').write(s)
print('ok')
