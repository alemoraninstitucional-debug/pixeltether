"""MEM=guest v3: guest ranges from /proc/self/maps (emulated by qemu-user: guest mappings only), real Rss/Pss
from /proc/self/task/<pid>/smaps (not intercepted by qemu: host truth). Sums host mappings that fall inside
a guest range. No match / zero -> -1, never a pass."""
p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
if 'task/%d/smaps' in s:
    print('already'); raise SystemExit
i = s.index('  if (mm && !strcmp(mm, "guest") && !strcmp(pid, "self")) {')
j = s.index('  snprintf(path, sizeof(path), "/proc/%s/status", pid);', i)
s = s[:i] + r'''  if (mm && !strcmp(mm, "guest") && !strcmp(pid, "self")) {
    static unsigned long gs[4096], ge[4096];
    int ng = 0;
    FILE *g = fopen("/proc/self/maps", "r");
    if (g) {
      while (ng < 4096 && fgets(line, sizeof(line), g))
        if (sscanf(line, "%lx-%lx", &gs[ng], &ge[ng]) == 2) ng++;
      fclose(g);
    }
    snprintf(path, sizeof(path), "/proc/self/task/%d/smaps", (int)getpid());
    g = fopen(path, "r");
    if (g && ng) {
      long r = 0, q = 0; int in = 0, matched = 0;
      while (fgets(line, sizeof(line), g)) {
        unsigned long a, b;
        if (sscanf(line, "%lx-%lx ", &a, &b) == 2 && strchr(line, '-') < strchr(line, ' ')) {
          in = 0;
          for (int k = 0; k < ng; k++) if (a >= gs[k] && a < ge[k]) { in = 1; matched++; break; }
        } else if (in && !strncmp(line, "Rss:", 4)) r += atol(line + 4);
        else if (in && !strncmp(line, "Pss:", 4)) q += atol(line + 4);
      }
      fclose(g);
      if (matched && r > 0) { *rss = r; *pss = q; }
      return;
    }
    if (g) fclose(g);
    return;
  }
''' + s[j:]
old = 'const bool ok = done == n && linked_ok && grow[0] < 8192 && grow[1] < 8192;'
assert s.count(old) == 1
s = s.replace(old, 'const bool ok = done == n && linked_ok && grow[0] < 8192 && grow[1] < 8192 && rssN[0] > 0 && rssN[1] > 0;')
open(p, 'w').write(s)
print('ok')
