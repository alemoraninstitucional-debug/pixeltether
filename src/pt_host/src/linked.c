/* Linked instances on one thread: every instance runs in its own coroutine; at a link boundary it yields
 * (port->wait) and the scheduler runs the others. Exactness comes from the core's boundary rule
 * (pt_link_port.h); the scheduler only has to keep everybody moving, and to start a frame only with that
 * frame's input. */
#include <stdlib.h>
#include <string.h>
#include "pt_host.h"
#include "pth_coro.h"

enum { Y_FRAME = 1, Y_WAIT = 2, Y_INPUT = 3 };
#define STACK (1u << 20)

struct pth_linked;
struct ent { struct pth_linked *L; unsigned side; };

struct pth_linked {
  const struct pth_backend *be;
  unsigned n;
  void *inst[PTH_MAX_PLAYERS];
  struct pth_coro *co[PTH_MAX_PLAYERS];
  struct ent ent[PTH_MAX_PLAYERS];
  uint32_t frames[PTH_MAX_PLAYERS];
  int at_frame_end[PTH_MAX_PLAYERS];
  int want_input[PTH_MAX_PLAYERS];
  uint32_t in[PTH_MAX_PLAYERS][PTH_INPUT_RING];
  uint32_t in_upto[PTH_MAX_PLAYERS];
  uint32_t goal;
  struct pt_link_port port;
  void (*on_frame)(void *ctx, unsigned side, uint32_t frame);
  void *ctx;
};

static int on(const struct pth_linked *L, unsigned i)
{
  return L->n < 2 || (L->port.active & (1u << i));
}

static void body(void *arg)
{
  struct ent *e = arg;
  struct pth_linked *L = e->L;
  const unsigned i = e->side;
  for (;;) {
    const uint32_t f = L->frames[i];
    /* unplugged sides run no more frames (they are frozen at their frame end until the room restarts) */
    while ((L->n >= 2 && !on(L, i)) || L->in_upto[i] <= f) {
      L->want_input[i] = 1;
      pth_coro_yield(L->co[i], Y_INPUT);
    }
    L->want_input[i] = 0;
    L->at_frame_end[i] = 0;
    L->be->set_input(L->inst[i], 0, L->in[i][f % PTH_INPUT_RING]);
    L->be->run(L->inst[i]);
    L->frames[i] = f + 1;
    L->at_frame_end[i] = 1;
    pth_coro_yield(L->co[i], Y_FRAME);
  }
}

static void port_wait(void *ctx, unsigned side)
{
  struct pth_linked *L = ctx;
  pth_coro_yield(L->co[side], Y_WAIT);
}

struct pth_linked *pth_linked_new(const struct pth_backend *be, void **inst, unsigned n,
                                  void (*on_frame)(void *ctx, unsigned side, uint32_t frame), void *ctx)
{
  if (n < 1 || n > PTH_MAX_PLAYERS) return NULL;
  struct pth_linked *L = calloc(1, sizeof(*L));
  if (!L) return NULL;
  L->be = be; L->n = n; L->on_frame = on_frame; L->ctx = ctx;
  for (unsigned i = 0; i < n; i++) {
    L->inst[i] = inst[i];
    L->ent[i].L = L; L->ent[i].side = i;
    L->co[i] = pth_coro_new(STACK, body, &L->ent[i]);
    L->at_frame_end[i] = 1;
    if (!L->co[i]) { pth_linked_free(L); return NULL; }
  }
  L->port.magic = PT_LINK_PORT_MAGIC;
  L->port.version = PT_LINK_PORT_VERSION;
  L->port.nsides = n;
  L->port.wait = port_wait;
  L->port.wait_ctx = L;
  return L;
}

int pth_linked_start(struct pth_linked *L)
{
  if (L->n < 2) return 0;                         /* one player: nothing to link */
  L->port.active = (1u << L->n) - 1;
  for (unsigned i = 0; i < L->n; i++)
    if (L->be->link_attach(L->inst[i], &L->port, i)) return -1;
  return 0;
}

int pth_linked_input(struct pth_linked *L, unsigned side, uint32_t frame, uint32_t buttons)
{
  if (side >= L->n) return -1;
  if (frame != L->in_upto[side]) return frame < L->in_upto[side] ? 0 : -1;   /* in order, no gaps */
  if (frame - L->frames[side] >= PTH_INPUT_RING) return -1;
  L->in[side][frame % PTH_INPUT_RING] = buttons;
  L->in_upto[side] = frame + 1;
  return 0;
}

uint32_t pth_linked_input_upto(const struct pth_linked *L, unsigned side)
{
  return side < L->n ? L->in_upto[side] : 0;
}

uint32_t pth_linked_goal(const struct pth_linked *L) { return L->goal; }

static uint64_t seqsum(const struct pth_linked *L)
{
  uint64_t s = 0;
  for (unsigned i = 0; i < L->n; i++) s += L->port.seq[i];
  return s;
}

/* resume i once; returns 1 if anything moved */
static int poke(struct pth_linked *L, unsigned i)
{
  if (L->want_input[i] && L->in_upto[i] <= L->frames[i]) return 0;   /* nothing to do without its input */
  const uint64_t s0 = seqsum(L);
  const uint32_t f0 = L->frames[i];
  if (pth_coro_resume(L->co[i]) == PTH_CORO_DONE) return 0;
  if (L->frames[i] != f0 && L->on_frame) L->on_frame(L->ctx, i, f0);
  return L->frames[i] != f0 || seqsum(L) != s0;
}

int pth_linked_step(struct pth_linked *L)
{
  const uint32_t goal = L->goal + 1;
  for (unsigned guard = 0; guard < 1000000; guard++) {
    int all = 1, progress = 0;
    for (unsigned i = 0; i < L->n; i++)
      if (on(L, i) && L->frames[i] < goal) all = 0;
    if (all) { L->goal = goal; return PTH_STEP_DONE; }
    for (unsigned i = 0; i < L->n; i++)
      if (on(L, i) && L->frames[i] < goal) progress |= poke(L, i);
    if (progress) continue;
    /* the ones still behind wait for a boundary that a leader passes only in its next frame */
    int need = 0;
    for (unsigned i = 0; i < L->n && !progress; i++)
      if (on(L, i) && L->frames[i] >= goal) {
        if (L->at_frame_end[i] && L->in_upto[i] <= L->frames[i]) need = 1;
        else progress |= poke(L, i);
      }
    if (progress) continue;
    for (unsigned i = 0; i < L->n; i++)
      if (on(L, i) && L->frames[i] < goal && L->in_upto[i] <= L->frames[i]) need = 1;
    if (need) return PTH_NEED_INPUT;
    break;
  }
  L->port.abort = 1;                              /* cannot happen with a correct core: stop cleanly */
  return PTH_STEP_STUCK;
}

/* run side i until it stands at a frame end (after it was unplugged it no longer waits) */
static int settle(struct pth_linked *L, unsigned i)
{
  for (unsigned guard = 0; !L->at_frame_end[i] && guard < 100000; guard++) {
    const uint32_t f0 = L->frames[i];
    if (pth_coro_resume(L->co[i]) == PTH_CORO_DONE) return -1;
    if (L->frames[i] != f0 && L->on_frame) L->on_frame(L->ctx, i, f0);
  }
  return L->at_frame_end[i] ? 0 : -1;
}

int pth_linked_drop(struct pth_linked *L, unsigned side)
{
  if (side >= L->n) return -1;
  __atomic_and_fetch(&L->port.active, ~(1u << side), __ATOMIC_SEQ_CST);
  return settle(L, side);
}

int pth_linked_finish(struct pth_linked *L)
{
  int rc = 0;
  L->port.abort = 1;
  __atomic_store_n(&L->port.active, 0, __ATOMIC_SEQ_CST);
  for (unsigned i = 0; i < L->n; i++)
    if (settle(L, i)) rc = -1;
  for (unsigned i = 0; i < L->n; i++)
    if (L->n >= 2) L->be->link_detach(L->inst[i]);
  return rc;
}

const struct pt_link_port *pth_linked_port(const struct pth_linked *L) { return &L->port; }

void pth_linked_free(struct pth_linked *L)
{
  if (!L) return;
  for (unsigned i = 0; i < L->n; i++) pth_coro_free(L->co[i]);
  free(L);
}
