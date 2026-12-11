/* room_replay: re-run a phone room game recorded by the server (<cache_dir>/link.rec, "PTREC1") on a PC and report
 * the first frame where the PC differs from the phone (what each instance put on the cable, and the state hash every
 * 60 frames). Same core build and ROM as the phone are needed (the recording holds the exact start states).
 *
 *   room_replay <core.so> <rom.gba> <link.rec>
 *
 * Output: "RESULT replay=MATCH frames=N" when every recorded frame matches (the phone emulated exactly what the PC
 * does: a game error then comes from the inputs), or "RESULT replay=DIFF slot=S frame=F ..." at the first mismatch. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "pt_host.h"
#include "pth_libretro.h"

typedef void (*cap_fn)(void *, size_t);
typedef size_t (*capd_fn)(int *);
typedef uint64_t (*hash_fn)(void);
typedef _Bool (*ovr_fn)(int, int);
typedef void (*hl_fn)(int);
typedef _Bool (*ld_fn)(const void *, size_t);

#define MAXS PTH_MAX_PLAYERS
#define MAXF (1u << 20)

struct exp { uint32_t crc, len, hash; uint8_t has_c, has_n, has_h; };

static const struct pth_backend *be;
static void *inst[MAXS];
static cap_fn fcap[MAXS];
static capd_fn fcapd[MAXS];
static hash_fn fhash[MAXS];
static hl_fn fhl[MAXS];
static uint8_t capbuf[MAXS][65536 + 4];
static struct exp *ex[MAXS];
static unsigned nslots, local_slot;
static uint32_t frames_checked, last_frame[MAXS];
static int diff_found;

static uint32_t be32(const uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }

static uint32_t crc32b(const uint8_t *p, size_t n)
{
  uint32_t c = 0xFFFFFFFFu;
  while (n--) { c ^= *p++; for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u))); }
  return ~c;
}

static void on_frame(void *ctx, unsigned s, uint32_t f)
{
  (void)ctx;
  int ovf = 0;
  size_t len = fcapd[s] ? fcapd[s](&ovf) : 0;
  last_frame[s] = f;
  if (f < MAXF && !diff_found) {
    const struct exp *e = &ex[s][f];
    const uint32_t crc = crc32b(capbuf[s] + 4, len);
    if ((e->has_n && e->len != len) || (e->has_c && e->crc != crc)) {
      printf("RESULT replay=DIFF slot=%u frame=%u cable: phone len %u crc %08x, pc len %zu crc %08x%s\n", s, f,
             e->len, e->crc, len, crc, s == local_slot ? " (the phone's own player)" : "");
      diff_found = 1;
    } else if (e->has_h && fhash[s] && (uint32_t)fhash[s]() != e->hash) {
      printf("RESULT replay=DIFF slot=%u frame=%u state hash: phone %08x, pc %08x%s\n", s, f, e->hash,
             (uint32_t)fhash[s](), s == local_slot ? " (the phone's own player)" : "");
      diff_found = 1;
    }
    if (s == 0) frames_checked = f + 1;
  }
  fhl[s]((int)s == (int)local_slot ? 0 : 1);       /* as the server's after_frame: only the phone's player renders */
  fcap[s](capbuf[s] + 4, 65536);
}

int main(int argc, char **argv)
{
  if (argc < 4) { fprintf(stderr, "usage: room_replay <core.so> <rom.gba> <link.rec>\n"); return 2; }
  FILE *fp = fopen(argv[3], "rb");
  if (!fp) { perror(argv[3]); return 2; }
  fseek(fp, 0, SEEK_END);
  long sz = ftell(fp);
  fseek(fp, 0, SEEK_SET);
  uint8_t *rec = malloc((size_t)sz);
  if (!rec || fread(rec, 1, (size_t)sz, fp) != (size_t)sz) { fprintf(stderr, "read failed\n"); return 2; }
  fclose(fp);
  if (sz < 24 || memcmp(rec, "PTREC1", 6)) { fprintf(stderr, "not a PTREC1 recording\n"); return 2; }
  nslots = be32(rec + 8);
  const int delay = (int)be32(rec + 12), interp = (int)be32(rec + 16);
  local_slot = be32(rec + 20);
  if (nslots < 1 || nslots > MAXS) { fprintf(stderr, "bad slot count\n"); return 2; }
  size_t off = 24;
  const uint8_t *st[MAXS];
  uint32_t stn[MAXS];
  for (unsigned s = 0; s < nslots; s++) {
    if (off + 4 > (size_t)sz) { fprintf(stderr, "truncated\n"); return 2; }
    stn[s] = be32(rec + off); off += 4;
    st[s] = rec + off; off += stn[s];
    if (off > (size_t)sz) { fprintf(stderr, "truncated state\n"); return 2; }
  }
  printf("recording: %u players, delay %d, interpreter %d, phone player slot %d, states", nslots, delay, interp,
         local_slot == 0xFF ? -1 : (int)local_slot);
  for (unsigned s = 0; s < nslots; s++) printf(" %u", stn[s]);
  printf(" bytes\n");

  /* expectations + inputs */
  struct { uint32_t f, b; } *in[MAXS];
  unsigned nin[MAXS] = { 0 }, cin[MAXS] = { 0 };
  for (unsigned s = 0; s < nslots; s++) {
    ex[s] = calloc(MAXF, sizeof(struct exp));
    in[s] = malloc(sizeof(*in[s]) * (((size_t)sz - off) / 12 + 1));
    if (!ex[s] || !in[s]) return 2;
  }
  uint32_t maxf = 0;
  for (size_t p = off; p + 12 <= (size_t)sz; p += 12) {
    const unsigned s = rec[p + 1];
    const uint32_t f = be32(rec + p + 4), v = be32(rec + p + 8);
    if (s >= nslots) continue;
    switch (rec[p]) {
    case 'I': in[s][nin[s]].f = f; in[s][nin[s]].b = v; nin[s]++; break;
    case 'C': if (f < MAXF) { ex[s][f].crc = v; ex[s][f].has_c = 1; if (f > maxf) maxf = f; } break;
    case 'N': if (f < MAXF) { ex[s][f].len = v; ex[s][f].has_n = 1; } break;
    case 'H': if (f < MAXF) { ex[s][f].hash = v; ex[s][f].has_h = 1; } break;
    }
  }

  struct pth_lr_cfg lc = { 0, "/tmp", "gpsp", NULL, NULL, NULL };
  struct pth_lr *lr = pth_lr_new(&lc);
  be = pth_lr_backend(lr);
  char err[256];
  for (unsigned s = 0; s < nslots; s++) {
    inst[s] = be->open(be->ctx, s, argv[1], err, sizeof(err));
    if (!inst[s] || be->load(inst[s], argv[2])) { fprintf(stderr, "slot %u: %s\n", s, err); return 2; }
    ovr_fn ovr = (ovr_fn)be->ext(inst[s], "retro_gpsp_twin_session_overrides");
    ld_fn ld = (ld_fn)be->ext(inst[s], "retro_gpsp_twin_load");
    fcap[s] = (cap_fn)be->ext(inst[s], "retro_pt_link_capture");
    fcapd[s] = (capd_fn)be->ext(inst[s], "retro_pt_link_captured");
    fhash[s] = (hash_fn)be->ext(inst[s], "retro_gpsp_twin_hash");
    fhl[s] = (hl_fn)be->ext(inst[s], "retro_pt_headless");
    if (!ovr || !ld || !fcap[s] || !fcapd[s] || !fhl[s]) { fprintf(stderr, "core lacks the link API\n"); return 2; }
    ovr(0, interp);
    if (!stn[s] || !ld(st[s], stn[s])) { fprintf(stderr, "slot %u: start state unusable\n", s); return 2; }
    ovr(1, interp);
    fhl[s]((int)s == (int)local_slot ? 0 : 1);
    if (be->set_headless) be->set_headless(inst[s], (int)s == (int)local_slot ? 0 : 1, (int)s == (int)local_slot ? 0 : 1);
    fcap[s](capbuf[s] + 4, 65536);
  }
  struct pth_linked *L = pth_linked_new(be, inst, nslots, on_frame, NULL);
  if (!L || pth_linked_start(L)) { fprintf(stderr, "linked start failed\n"); return 2; }
  for (;;) {
    const uint32_t g = pth_linked_goal(L);
    for (unsigned s = 0; s < nslots; s++)
      while (cin[s] < nin[s] && in[s][cin[s]].f <= g + 8) {
        if (pth_linked_input(L, s, in[s][cin[s]].f, in[s][cin[s]].b) < 0) break;
        cin[s]++;
      }
    if (diff_found || g > maxf) break;
    const int rc = pth_linked_step(L);
    if (rc == PTH_NEED_INPUT) break;
    if (rc == PTH_STEP_STUCK) { printf("RESULT replay=STUCK frame=%u\n", g); return 1; }
  }
  if (!diff_found)
    printf("RESULT replay=MATCH frames=%u (recorded up to %u): the PC emulated exactly what the phone did\n",
           frames_checked, maxf + 1);
  pth_linked_finish(L);
  return diff_found ? 1 : 0;
}
