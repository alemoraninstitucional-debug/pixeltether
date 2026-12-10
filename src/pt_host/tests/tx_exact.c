/* Cycle-exact transcript test.
 *
 *   tx_exact <core.so> <rom.gba> <players 2-4> <frames> [--interp] [--record FILE] [--hold]
 *       runs the players' linked host copies (capturing each one's transcript) and, for every player, a
 *       separate replay copy fed only with that player's transcript and input; after EVERY frame the twin
 *       hash (machine state + save memory) and the link position of each replay copy must equal its host
 *       copy's. --record writes inputs + transcripts + host hashes to FILE. --hold gives inputs only one
 *       frame ahead when the scheduler asks (PTH_NEED_INPUT path).
 *   tx_exact --replay FILE <core.so> <rom.gba> [--interp]
 *       replays a recorded run with another build / ABI (e.g. arm64 under QEMU) and compares the hashes:
 *       the cross-ABI determinism check.
 * Prints RESULT lines. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include "pt_host.h"
#include "pth_libretro.h"

#define RING 16
#define CAP 65536

typedef void (*cap_fn)(void *, size_t);
typedef size_t (*capd_fn)(int *);
typedef void (*rat_fn)(unsigned, unsigned);
typedef int (*feed_fn)(const void *, size_t);
typedef size_t (*fst_fn)(int *, uint64_t *);
typedef size_t (*ls_fn)(void *, size_t);
typedef uint64_t (*hash_fn)(void);
typedef _Bool (*ovr_fn)(int, int);
typedef void (*hl_fn)(int);
typedef size_t (*ssz_fn)(void);
typedef _Bool (*sv_fn)(void *, size_t);
typedef _Bool (*ld_fn)(const void *, size_t);

struct side_ring { uint8_t *tx[RING]; size_t len[RING]; uint64_t hash[RING]; uint8_t ls[RING][128]; size_t lsn[RING]; };

static const struct pth_backend *be;
static void *H[4], *R[4];
static unsigned n;
static uint8_t capbuf[4][CAP];
static struct side_ring ring[4];
static int interp;
static FILE *rec;
static unsigned long long tx_bytes, tx_max, overflow;

static void *X(void *inst, const char *s)
{
  void *p = be->ext(inst, s);
  if (!p) { fprintf(stderr, "core lacks %s\n", s); exit(2); }
  return p;
}

static uint32_t pad(unsigned side, uint32_t f)
{
  uint32_t x = (f * 2654435761u) ^ (side * 0x9E3779B9u);
  x ^= x >> 15; x *= 0x2c1b3c6du; x ^= x >> 12;
  return (f % 7 < 3) ? (x & 0x3FF) : 0;      /* buttons pressed on some frames */
}

static uint64_t linkhash(const uint8_t *ls, size_t n_)
{
  uint64_t h = 0xcbf29ce484222325ULL;
  for (size_t i = 0; i < n_; i++) { h ^= ls[i]; h *= 0x100000001b3ULL; }
  return h;
}

static void on_frame(void *ctx, unsigned side, uint32_t frame)
{
  (void)ctx;
  int ovf = 0;
  size_t len = ((capd_fn)X(H[side], "retro_pt_link_captured"))(&ovf);
  if (ovf) overflow++;
  struct side_ring *r = &ring[side];
  const unsigned k = frame % RING;
  free(r->tx[k]);
  r->tx[k] = malloc(len ? len : 1);
  memcpy(r->tx[k], capbuf[side], len);
  r->len[k] = len;
  tx_bytes += len;
  if (len > tx_max) tx_max = len;
  ((cap_fn)X(H[side], "retro_pt_link_capture"))(capbuf[side], CAP);
  r->hash[k] = ((hash_fn)X(H[side], "retro_gpsp_twin_hash"))();
  r->lsn[k] = ((ls_fn)X(H[side], "retro_pt_link_state"))(r->ls[k], sizeof(r->ls[k]));
}

static void *open_inst(unsigned idx, const char *core, const char *rom)
{
  char err[256] = "";
  void *in = be->open(be->ctx, idx, core, err, sizeof(err));
  if (!in) { fprintf(stderr, "open %u: %s\n", idx, err); exit(2); }
  if (be->load(in, rom)) { fprintf(stderr, "load %u failed\n", idx); exit(2); }
  /* pins the RTC to the deterministic clock (the built-in BIOS swap needs PC outside the BIOS: not at boot;
   * with no BIOS file the built-in one is used anyway) */
  if (!((ovr_fn)X(in, "retro_gpsp_twin_session_overrides"))(0, interp)) { fprintf(stderr, "overrides refused\n"); exit(2); }
  ((hl_fn)X(in, "retro_pt_headless"))(1);
  return in;
}

static const char *opt(void *ctx, const char *key)
{
  (void)ctx;
  if (!strcmp(key, "gpsp_drc")) return interp ? "disabled" : "enabled";
  return NULL;
}

/* one replay frame for side s; returns 0 when it matches the host copy */
static int replay_frame(void *inst, unsigned s, uint32_t f, const uint8_t *tx, size_t len, uint64_t want_hash,
                        const uint8_t *want_ls, size_t want_lsn, int *why)
{
  if (((feed_fn)X(inst, "retro_pt_link_feed"))(tx, len)) { *why = 4; return -1; }
  be->set_input(inst, 0, pad(s, f));
  be->run(inst);
  int err = 0;
  uint64_t recs = 0;
  size_t left = ((fst_fn)X(inst, "retro_pt_link_feed_status"))(&err, &recs);
  if (err) { *why = 10 + err; return -1; }
  if (left) { *why = 5; return -1; }
  uint8_t ls[128];
  size_t lsn = ((ls_fn)X(inst, "retro_pt_link_state"))(ls, sizeof(ls));
  if (lsn != want_lsn || memcmp(ls, want_ls, lsn)) { *why = 6; return -1; }
  {
    uint64_t got = ((hash_fn)X(inst, "retro_gpsp_twin_hash"))();
    if (getenv("TXDBG") && f < 3) fprintf(stderr, "side %u frame %u hash %016llx want %016llx len %zu\n", s, f,
                                       (unsigned long long)got, (unsigned long long)want_hash, len);
    if (got != want_hash) { *why = 7; return -1; }
  }
  return 0;
}

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static int replay_file(const char *file, const char *core, const char *rom)
{
  FILE *f = fopen(file, "rb");
  if (!f) { perror(file); return 2; }
  uint32_t hdr[3];
  if (fread(hdr, 4, 3, f) != 3 || hdr[0] != 0x50545852u) { fprintf(stderr, "bad file\n"); return 2; }
  n = hdr[1];
  const uint32_t frames = hdr[2];
  for (unsigned s = 0; s < n; s++) {
    R[s] = open_inst(s, core, rom);
    uint32_t sz;
    void *st;
    if (fread(&sz, 4, 1, f) != 1 || sz != ((ssz_fn)X(R[s], "retro_gpsp_twin_state_size"))() || !(st = malloc(sz)) ||
        fread(st, 1, sz, f) != sz || !((ld_fn)X(R[s], "retro_gpsp_twin_load"))(st, sz)) {
      fprintf(stderr, "start state %u unusable\n", s);
      return 2;
    }
    free(st);
    ((rat_fn)X(R[s], "retro_pt_link_replay_attach"))(s, n);
  }
  static uint8_t buf[CAP];
  unsigned long long bad = 0, checked = 0;
  int first_why = 0;
  uint32_t first_f = 0;
  double t0 = now_s();
  for (uint32_t fr = 0; fr < frames; fr++)
    for (unsigned s = 0; s < n; s++) {
      uint32_t len, lsn;
      uint64_t hash;
      uint8_t ls[128];
      if (fread(&len, 4, 1, f) != 1 || len > CAP || fread(buf, 1, len, f) != len || fread(&hash, 8, 1, f) != 1 ||
          fread(&lsn, 4, 1, f) != 1 || lsn > sizeof(ls) || fread(ls, 1, lsn, f) != lsn) {
        fprintf(stderr, "short file\n");
        return 2;
      }
      int why = 0;
      if (!bad) {
        checked++;
        if (replay_frame(R[s], s, fr, buf, len, hash, ls, lsn, &why)) { bad++; first_why = why; first_f = fr; }
      }
    }
  double dt = now_s() - t0;
  printf("replay %s: players=%u frames=%u checked=%llu engine=%s %.1f fps per copy\n", file, n, frames, checked,
         interp ? "interpreter" : "dynarec", frames * n / dt / n);
  if (bad)
    printf("RESULT tx_replay=FAIL first divergence frame %u (reason %d)\n", first_f, first_why);
  else
    printf("RESULT tx_replay=PASS\n");
  return bad ? 1 : 0;
}

int main(int argc, char **argv)
{
  const char *recfile = NULL, *replay = NULL;
  int hold = 0;
  char *pos[8];
  int np = 0;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--interp")) interp = 1;
    else if (!strcmp(argv[i], "--hold")) hold = 1;
    else if (!strcmp(argv[i], "--record") && i + 1 < argc) recfile = argv[++i];
    else if (!strcmp(argv[i], "--replay") && i + 1 < argc) replay = argv[++i];
    else if (np < 8) pos[np++] = argv[i];
  }
  struct pth_lr_cfg cfg = { 0, "/tmp", "gpsp", opt, NULL, NULL };
  struct pth_lr *lr = pth_lr_new(&cfg);
  be = pth_lr_backend(lr);
  if (replay) {
    if (np < 2) return 2;
    return replay_file(replay, pos[0], pos[1]);
  }
  if (np < 4) { fprintf(stderr, "usage: see source\n"); return 2; }
  const char *core = pos[0], *rom = pos[1];
  n = (unsigned)atoi(pos[2]);
  const uint32_t frames = (uint32_t)atoi(pos[3]);
  if (n < 2 || n > 4) return 2;
  for (unsigned s = 0; s < n; s++) H[s] = open_inst(s, core, rom);
  for (unsigned s = 0; s < n; s++) R[s] = open_inst(4 + s, core, rom);
  /* like a room: each console's state (it carries the pinned RTC base) is uploaded to its host copy */
  void *start[4];
  const size_t ssz = ((ssz_fn)X(R[0], "retro_gpsp_twin_state_size"))();
  for (unsigned s = 0; s < n; s++) {
    start[s] = malloc(ssz);
    if (!((sv_fn)X(R[s], "retro_gpsp_twin_save"))(start[s], ssz) || !((ld_fn)X(H[s], "retro_gpsp_twin_load"))(start[s], ssz)) {
      fprintf(stderr, "state upload failed\n");
      return 2;
    }
  }
  struct pth_linked *L = pth_linked_new(be, H, n, on_frame, NULL);
  for (unsigned s = 0; s < n; s++) ((cap_fn)X(H[s], "retro_pt_link_capture"))(capbuf[s], CAP);
  if (!L || pth_linked_start(L)) { fprintf(stderr, "link start failed\n"); return 2; }
  for (unsigned s = 0; s < n; s++) ((rat_fn)X(R[s], "retro_pt_link_replay_attach"))(s, n);
  if (recfile) {
    rec = fopen(recfile, "wb");
    uint32_t hdr[3] = { 0x50545852u, n, frames };
    fwrite(hdr, 4, 3, rec);
    for (unsigned s = 0; s < n; s++) {
      uint32_t sz = (uint32_t)ssz;
      fwrite(&sz, 4, 1, rec);
      fwrite(start[s], 1, ssz, rec);
    }
  }
  unsigned long long bad = 0, need_input = 0;
  int first_why = 0;
  uint32_t first_f = 0, first_s = 0;
  double t0 = now_s(), host_t = 0;
  for (uint32_t f = 0; f < frames; f++) {
    for (unsigned s = 0; s < n; s++) {
      if (!hold && f == 0) pth_linked_input(L, s, 0, pad(s, 0));
      if (!hold) pth_linked_input(L, s, f + 1, pad(s, f + 1));
      else pth_linked_input(L, s, f, pad(s, f));
    }
    double a = now_s();
    int rc;
    while ((rc = pth_linked_step(L)) == PTH_NEED_INPUT) {
      need_input++;
      for (unsigned s = 0; s < n; s++) pth_linked_input(L, s, f + 1, pad(s, f + 1));
    }
    host_t += now_s() - a;
    if (rc != PTH_STEP_DONE) { printf("RESULT tx_exact=FAIL scheduler stuck at frame %u\n", f); return 1; }
    for (unsigned s = 0; s < n; s++) {
      const unsigned k = f % RING;
      struct side_ring *r = &ring[s];
      if (rec) {
        uint32_t len = (uint32_t)r->len[k], lsn = (uint32_t)r->lsn[k];
        fwrite(&len, 4, 1, rec); fwrite(r->tx[k], 1, len, rec); fwrite(&r->hash[k], 8, 1, rec);
        fwrite(&lsn, 4, 1, rec); fwrite(r->ls[k], 1, lsn, rec);
      }
      int why = 0;
      if (!bad && replay_frame(R[s], s, f, r->tx[k], r->len[k], r->hash[k], r->ls[k], r->lsn[k], &why)) {
        bad++; first_why = why; first_f = f; first_s = s;
      }
    }
  }
  double dt = now_s() - t0;
  const struct pt_link_port *p = pth_linked_port(L);
  printf("tx_exact: players=%u frames=%u engine=%s boundaries=%llu transfers=%llu (%.1f/frame) "
         "transcript avg %.0f B max %llu B per copy-frame, overflow %llu, need_input %llu, host %.0f fps, total %.1f s\n",
         n, frames, interp ? "interpreter" : "dynarec", (unsigned long long)p->boundaries,
         (unsigned long long)p->transfers, (double)p->transfers / frames, (double)tx_bytes / frames / n, tx_max,
         overflow, need_input, frames / host_t, dt);
  if (rec) fclose(rec);
  pth_linked_finish(L);
  if (bad)
    printf("RESULT tx_exact=FAIL side %u frame %u reason %d (4 feed 5 leftover 6 link 7 hash 1x err)\n", first_s,
           first_f, first_why);
  else if (!p->transfers)
    printf("RESULT tx_exact=FAIL no transfers happened\n");
  else
    printf("RESULT tx_exact=PASS\n");
  return bad || !p->transfers ? 1 : 0;
}
