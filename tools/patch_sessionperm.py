"""gpSP: refuse a session.json readable by group/others or owned by someone else (same rule as Gambatte)."""
p = '/root/gbl/v07/src/gpsp/libretro/replica_net.c'
s = open(p).read()
old = '''  const char *cands[] = { own[0] ? own : NULL, "/tmp/pixeltether/session.json",
                          "/run/pixeltether/session.json" };
  return value_in_files(cands, 3, key, out, len);'''
new = '''  const char *cands[] = { own[0] ? own : NULL, "/tmp/pixeltether/session.json",
                          "/run/pixeltether/session.json" };
  for (unsigned i = 0; i < 3; i++) {
    struct stat st_;
    if (!cands[i] || stat(cands[i], &st_))
      continue;
    /* first existing file decides: it must be private to the player */
    if ((st_.st_mode & 077) || (st_.st_uid != geteuid() && st_.st_uid != 0)) {
      logf_("session.json ignored: not private (mode %o)", (unsigned)(st_.st_mode & 0777));
      return false;
    }
    return value_in_files(cands + i, 1, key, out, len);
  }
  return false;'''
if 'not private (mode' not in s:
    assert s.count(old) == 1
    s = s.replace(old, new)
    if '#include <sys/stat.h>' not in s:
        s = s.replace('#include "pt_sha256.h"\n', '#include <sys/stat.h>\n#include "pt_sha256.h"\n', 1)
    open(p, 'w').write(s)
print('ok')
