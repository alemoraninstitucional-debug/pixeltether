p = '/root/gbl/v07/src/gpsp/libretro/replica_net.c'
s = open(p).read()
old = '''static bool status_value(const char *key, char *out, size_t len)
{
  const char *cands[] = { getenv("PIXELTETHER_STATUS"), "/tmp/pixeltether/status.json",
                          "/run/pixeltether/status.json", NULL };
  for (unsigned i = 0; i < 4; i++) {'''
new = '''static bool value_in_files(const char *const *cands, unsigned ncand, const char *key,
                           char *out, size_t len);
static bool status_value(const char *key, char *out, size_t len)
{
  const char *cands[] = { getenv("PIXELTETHER_STATUS"), "/tmp/pixeltether/status.json",
                          "/run/pixeltether/status.json" };
  return value_in_files(cands, 3, key, out, len);
}

/* Session secrets live in session.json (mode 0600, owned by the player)
 * next to status.json, never in the world-readable status file. */
static bool session_value(const char *key, char *out, size_t len)
{
  char own[4096] = "";
  const char *st = getenv("PIXELTETHER_STATUS");
  if (st && *st) {
    const char *sl = strrchr(st, '/');
    snprintf(own, sizeof(own), "%.*ssession.json", sl ? (int)(sl - st + 1) : 0, st);
  }
  const char *cands[] = { own[0] ? own : NULL, "/tmp/pixeltether/session.json",
                          "/run/pixeltether/session.json" };
  return value_in_files(cands, 3, key, out, len);
}

static bool value_in_files(const char *const *cands, unsigned ncand, const char *key,
                           char *out, size_t len)
{
  for (unsigned i = 0; i < ncand; i++) {'''
assert s.count(old) == 1
s = s.replace(old, new)
for k in ('session_key', 'session_id'):
    o = 'else status_value("%s",' % k
    assert s.count(o) == 1, o
    s = s.replace(o, 'else session_value("%s",' % k)
open(p, 'w').write(s)
print('ok')
