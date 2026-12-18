/* Stackful coroutines for pt_host: each emulator instance runs on its own stack inside ONE host thread and
 * hands control back at link boundaries (a few hundred nanoseconds, no kernel call). */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include "pth_coro.h"

void pth_ctx_switch(void **save_sp, void *load_sp);
void pth_ctx_boot(void);

struct pth_coro {
  void *sp, *caller_sp;
  int value, done;
  void *map;
  size_t map_len;
  void (*fn)(void *);
  void *arg;
};

static void coro_main(struct pth_coro *c)
{
  c->fn(c->arg);
  c->done = 1;
  pth_ctx_switch(&c->sp, c->caller_sp);
  abort();                                         /* a finished coroutine is never resumed */
}

struct pth_coro *pth_coro_new(size_t stack, void (*fn)(void *), void *arg)
{
  struct pth_coro *c = calloc(1, sizeof(*c));
  if (!c) return NULL;
  long pg = sysconf(_SC_PAGESIZE);
  if (pg <= 0) pg = 4096;
  stack = (stack + (size_t)pg - 1) & ~((size_t)pg - 1);
  c->map_len = stack + (size_t)pg;                 /* + guard page at the low end */
  c->map = mmap(NULL, c->map_len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (c->map == MAP_FAILED) { free(c); return NULL; }
  mprotect(c->map, (size_t)pg, PROT_NONE);
  c->fn = fn;
  c->arg = arg;
  uintptr_t top = ((uintptr_t)c->map + c->map_len) & ~(uintptr_t)15;
#if defined(__x86_64__)
  /* layout read by pth_ctx_switch: [csr][r15][r14][r13][r12][rbx][rbp][ret] ; after ret rsp % 16 == 0 */
  uint64_t *ret = (uint64_t *)(top - 24);
  ret[0] = (uint64_t)(uintptr_t)pth_ctx_boot;
  uint64_t *s = ret - 7;
  memset(s, 0, 7 * 8);
  s[0] = 0x1F80 | (uint64_t)0x037F << 32;          /* mxcsr | x87 control word */
  s[3] = (uint64_t)(uintptr_t)coro_main;           /* r13 */
  s[4] = (uint64_t)(uintptr_t)c;                   /* r12 */
  c->sp = s;
#elif defined(__aarch64__)
  uint64_t *s = (uint64_t *)(top - 176);
  memset(s, 0, 176);
  s[0] = (uint64_t)(uintptr_t)c;                   /* x19 */
  s[1] = (uint64_t)(uintptr_t)coro_main;           /* x20 */
  s[11] = (uint64_t)(uintptr_t)pth_ctx_boot;       /* x30 */
  c->sp = s;
#endif
  return c;
}

int pth_coro_resume(struct pth_coro *c)
{
  if (c->done) return PTH_CORO_DONE;
  pth_ctx_switch(&c->caller_sp, c->sp);
  return c->done ? PTH_CORO_DONE : c->value;
}

void pth_coro_yield(struct pth_coro *c, int value)
{
  c->value = value;
  pth_ctx_switch(&c->sp, c->caller_sp);
}

int pth_coro_done(const struct pth_coro *c) { return c->done; }

void pth_coro_free(struct pth_coro *c)
{
  if (!c) return;
  munmap(c->map, c->map_len);
  free(c);
}
