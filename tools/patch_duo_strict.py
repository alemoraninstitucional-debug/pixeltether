p = '/root/gbl/v07/tests/pt_duo.c'
s = open(p).read()
s = s.replace('''static void report(const char *when)
{''', '''static int linked_ok; /* set by report(): both pairs open, hashes matched */
static void report(const char *when)
{
  linked_ok = 1;''', 1)
s = s.replace('''           *(const uint32_t *)(ram + 8), *(const uint32_t *)(ram + 12), st);''',
'''           *(const uint32_t *)(ram + 8), *(const uint32_t *)(ram + 12), st);
    const char *h = strstr(st, "hashes=");
    if (!strstr(st, "open=1") || !strstr(st, "failed=0") || !h || atoi(h + 7) < 1)
      linked_ok = 0;''', 1)
s = s.replace('''  rc = (D[0].msgs_disconnected || D[1].msgs_disconnected) ? 1 : 0;''',
'''  rc = (D[0].msgs_disconnected || D[1].msgs_disconnected || !linked_ok) ? 1 : 0;''', 1)
s = s.replace('''      bool ok2 = D[0].msgs_connected >= 2''', '''      bool ok2 = linked_ok && D[0].msgs_connected >= 2''', 1)
open(p, 'w').write(s)
print(s.count('linked_ok'))
