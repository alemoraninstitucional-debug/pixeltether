#ifndef PTH_CORO_H
#define PTH_CORO_H
#include <stddef.h>

#define PTH_CORO_DONE (-1)
struct pth_coro;
struct pth_coro *pth_coro_new(size_t stack, void (*fn)(void *), void *arg);
int pth_coro_resume(struct pth_coro *c);           /* value passed to yield, or PTH_CORO_DONE */
void pth_coro_yield(struct pth_coro *c, int value); /* only from inside c */
int pth_coro_done(const struct pth_coro *c);
void pth_coro_free(struct pth_coro *c);

#endif
