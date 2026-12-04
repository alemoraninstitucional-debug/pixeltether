p = '/root/gbl/v07/src/gpsp/twin_link.c'
s = open(p).read()
if 'tw_trace' not in s:
    s = s.replace('void twin_attach(struct twin_port *port, unsigned side)\n{',
'''/* Developer aid: PIXELTETHER_TRACE_DIR=<dir> logs the first boundaries. */
static FILE *tw_trace;
static unsigned tw_trace_n;
void twin_attach(struct twin_port *port, unsigned side)
{
  if (tw_trace) { fclose(tw_trace); tw_trace = NULL; }
  {
    const char *dir = getenv("PIXELTETHER_TRACE_DIR");
    if (dir) {
      char path[512];
      snprintf(path, sizeof(path), "%s/side%u_%p.log", dir, side & 1, (void *)&tw);
      tw_trace = fopen(path, "w");
      tw_trace_n = 0;
    }
  }''', 1)
    s = s.replace('''  if (!exchange(&mine, &theirs)) {
    twin_detach();
    return;
  }
''', '''  if (!exchange(&mine, &theirs)) {
    twin_detach();
    return;
  }
  if (tw_trace && tw_trace_n++ < 20000)
    fprintf(tw_trace, "k=%u now=%llu nb=%llu pc=%08x ticks=%u ex=%d m=%u/%u s=%04x/%04x st=%u/%u at=%llu\\n",
            mine.k, (unsigned long long)tw.now, (unsigned long long)tw.next_b, reg[REG_PC],
            (unsigned)cpu_ticks, (int)execute_cycles, mine.multi, theirs.multi, mine.send, theirs.send,
            mine.start, theirs.start, (unsigned long long)(mine.start ? mine.start_at : theirs.start_at));
''', 1)
    if '#include <stdio.h>' not in s:
        s = '#include <stdio.h>\n#include <stdlib.h>\n' + s
    open(p, 'w').write(s)
    print('patched')
