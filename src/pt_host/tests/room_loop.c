/* Phone-room loopback test (x86_64, one process): the link server (PTH1 v2, real UDP pairing + TCP on 127.0.0.1)
 * plus N thin-client consoles, each running its own replay copy of gpSP fed only with its transcript.
 *
 *   room_loop <core.so> <rom.gba> <players> <frames> <cache dir> [--trust FILE] [--delay D] [--corrupt F]
 *
 * --trust FILE: trusted list (pth_trust_parse format); default: the core itself is trusted.
 * --corrupt F : console 0 flips one byte of its work RAM after frame F: the hash check must catch it and the
 *               server must resync that console (its later hashes match again).
 * Each console checks: transcripts consumed exactly (no leftovers / errors), hashes every 60 frames (sent to the
 * server, which compares them with its own copy). Prints RESULT lines. */
#define _GNU_SOURCE
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "pt_host.h"
#include "pth_client.h"
#include "pth_libretro.h"
#include "libretro.h"

typedef void (*rat_fn)(unsigned, unsigned);
typedef int (*feed_fn)(const void *, size_t);
typedef size_t (*fst_fn)(int *, uint64_t *);
typedef uint64_t (*hash_fn)(void);
typedef _Bool (*ovr_fn)(int, int);
typedef void (*hl_fn)(int);
typedef size_t (*ssz_fn)(void);
typedef _Bool (*sv_fn)(void *, size_t);
typedef _Bool (*ld_fn)(const void *, size_t);
typedef _Bool (*lss_fn)(const void *, size_t);
typedef const char *(*bid_fn)(void);
typedef unsigned (*abi_fn)(void);
typedef void *(*md_fn)(unsigned);

static const struct pth_backend *be;
static int resyncs_seen, refused_seen, notices;
static char last_refusal[256];

static void *X(void *inst, const char *s)
{
  void *p = be->ext(inst, s);
  if (!p) { fprintf(stderr, "core lacks %s\n", s); exit(2); }
  return p;
}

static void hev(void *ctx, int e, int slot, int v, const char *text)
{
  (void)ctx;
  if (e == PTH_EV_RESYNC) resyncs_seen++;
  if (e == PTH_EV_LOG || e == PTH_EV_RESYNC || e == PTH_EV_ERROR || e == PTH_EV_STARTED || e == PTH_EV_ENDED)
    fprintf(stderr, "[server] ev %d slot %d v %d %s\n", e, slot, v, text ? text : "");
}

static void *server_main(void *h) { pth_host_run(h); return NULL; }

static double now_s(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec / 1e9;
}

static uint16_t pad(unsigned s, uint32_t f, unsigned D)
{
  if (f < D) return 0;                                /* frames before the first sent input: no buttons */
  uint32_t x = (f * 2654435761u) ^ (s * 0x9E3779B9u);
  x ^= x >> 15; x *= 0x2c1b3c6du; x ^= x >> 12;
  return (f % 7 < 3) ? (uint16_t)(x & 0x3FF) : 0;
}

static uint8_t *slurp(const char *p, size_t *n)
{
  FILE *f = fopen(p, "rb");
  if (!f) return NULL;
  fseek(f, 0, SEEK_END);
  long k = ftell(f);
  fseek(f, 0, SEEK_SET);
  uint8_t *b = malloc((size_t)k + 1);
  if (b && fread(b, 1, (size_t)k, f) != (size_t)k) { free(b); b = NULL; }
  fclose(f);
  *n = (size_t)k;
  return b;
}

struct console {
  void *inst;
  struct pth_client *cl;
  uint8_t *state;
  size_t ssz;
  uint32_t frame;
  unsigned players, slot, delay, K;
  int started, done, bad;
  unsigned stalls_ms, hashes;
  double wait_t;
};

int main(int argc, char **argv)
{
  setenv("PIXELTETHER_R2_HOLD", "1", 0);   /* tests tap R2 to end a link (the consoles need a 1 s hold) */
  const char *trust_file = NULL;
  int copies = 0;
  int D = 2, corrupt_at = -1;
  char *pos[8];
  int np = 0;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--trust") && i + 1 < argc) trust_file = argv[++i];
    else if (!strcmp(argv[i], "--delay") && i + 1 < argc) D = atoi(argv[++i]);
    else if (!strcmp(argv[i], "--corrupt") && i + 1 < argc) corrupt_at = atoi(argv[++i]);
    else if (!strcmp(argv[i], "--copies")) copies = 1;   /* Android path: per-slot dlopen copies */
    else if (np < 8) pos[np++] = argv[i];
  }
  if (np < 5) { fprintf(stderr, "usage: see source\n"); return 2; }
  const char *core = pos[0], *rom = pos[1], *cache = pos[4];
  const unsigned n = (unsigned)atoi(pos[2]);
  const uint32_t frames = (uint32_t)atoi(pos[3]);
  struct pth_lr_cfg lc = { copies, "/tmp", "gpsp", NULL, NULL, NULL };
  struct pth_lr *lr = pth_lr_new(&lc);
  be = pth_lr_backend(lr);

  /* consoles: own copy, state saved "at L2" */
  struct console C[4];
  memset(C, 0, sizeof(C));
  size_t rom_n = 0;
  uint8_t *rom_b = slurp(rom, &rom_n);
  char err[256];
  const char *build = NULL;
  unsigned link_abi = 0;
  for (unsigned s = 0; s < n; s++) {
    char ccore[600];
    snprintf(ccore, sizeof(ccore), "%s", core);
    if (copies) {   /* dlopen of one path twice gives one shared library: every console gets its own file */
      size_t cn = 0;
      uint8_t *cb = slurp(core, &cn);
      snprintf(ccore, sizeof(ccore), "%s/console%u.so", cache, s);
      FILE *cf = fopen(ccore, "wb");
      if (!cb || !cf || fwrite(cb, 1, cn, cf) != cn) { fprintf(stderr, "copy core\n"); return 2; }
      fclose(cf); free(cb);
    }
    C[s].inst = be->open(be->ctx, 4 + s, ccore, err, sizeof(err));
    if (!C[s].inst || be->load(C[s].inst, rom)) { fprintf(stderr, "console %u: %s\n", s, err); return 2; }
    ((ovr_fn)X(C[s].inst, "retro_gpsp_twin_session_overrides"))(0, 0);
    for (unsigned k = 0; k < 30 + 7 * s; k++) be->run(C[s].inst);        /* each console somewhere in its game */
    ((ovr_fn)X(C[s].inst, "retro_gpsp_twin_session_overrides"))(1, 0);
    ((hl_fn)X(C[s].inst, "retro_pt_headless"))(1);
    C[s].ssz = ((ssz_fn)X(C[s].inst, "retro_gpsp_twin_state_size"))();
    C[s].state = malloc(C[s].ssz);
    ((sv_fn)X(C[s].inst, "retro_gpsp_twin_save"))(C[s].state, C[s].ssz);
    build = ((bid_fn)X(C[s].inst, "retro_pt_build_id"))();
    link_abi = ((abi_fn)X(C[s].inst, "retro_pt_link_abi"))();
  }

  /* trusted list */
  struct pth_trusted_core trusted[8];
  unsigned nt = 0;
  if (trust_file) {
    size_t tn;
    char *txt = (char *)slurp(trust_file, &tn);
    if (txt) { txt[tn] = 0; nt = pth_trust_parse(txt, trusted, 8); free(txt); }
  } else {
    uint64_t sz;
    memset(&trusted[0], 0, sizeof(trusted[0]));
    pth_file_sha256(core, trusted[0].sha256, &sz);
    trusted[0].size = (uint32_t)sz;
    trusted[0].link_abi = link_abi;
    snprintf(trusted[0].abi, sizeof(trusted[0].abi), "x86_64");
    snprintf(trusted[0].build_id, sizeof(trusted[0].build_id), "%s", build);
    nt = 1;
  }
  struct pth_host_cfg hc;
  memset(&hc, 0, sizeof(hc));
  hc.be = be; hc.name = "TestPhone"; hc.cache_dir = cache; hc.abi = "x86_64"; hc.bind_ip = "127.0.0.1";
  hc.pair_port = 47871; hc.pth_port = 47875; hc.auto_accept = 1; hc.max_players = (int)n; hc.hash_every = 60;
  hc.trusted = trusted; hc.ntrusted = nt; hc.event = hev;
  struct pth_host *H = pth_host_new(&hc);
  pth_host_set_delay(H, D);
  pthread_t th;
  pthread_create(&th, NULL, server_main, H);
  struct timespec ts = { 0, 200000000 };
  nanosleep(&ts, NULL);

  for (unsigned s = 0; s < n; s++) {
    uint8_t sid[8], key[32];
    char name[16];
    snprintf(name, sizeof(name), "Console%u", s + 1);
    if (pth_client_pair("127.0.0.1", 47871, name, 5000, sid, key)) { printf("RESULT room_loop=FAIL pairing %u\n", s); return 1; }
    struct pth_client_cfg cc;
    memset(&cc, 0, sizeof(cc));
    cc.host = "127.0.0.1"; cc.port = 47875; memcpy(cc.sid, sid, 8); memcpy(cc.key, key, 32);
    cc.name = name; cc.build_id = build; cc.link_abi = link_abi; cc.core_path = core;
    cc.rom = rom_b; cc.rom_size = rom_n; cc.title = "test";
    cc.state = C[s].state; cc.state_size = C[s].ssz;
    C[s].cl = pth_client_new(&cc);
  }

  const double t0 = now_s();
  double tplay = 0;
  unsigned done = 0;
  while (done < n && now_s() - t0 < 300) {
    int progress = 0;
    for (unsigned s = 0; s < n; s++) {
      struct console *c = &C[s];
      if (c->done) continue;
      int ph = pth_client_poll(c->cl, 0);
      if (ph == PTH_C_FAILED) {
        snprintf(last_refusal, sizeof(last_refusal), "%s", pth_client_error(c->cl));
        refused_seen++;
        c->done = 1; done++;
        continue;
      }
      if (ph != PTH_C_PLAYING) continue;
      if (!c->started) {
        pth_client_start_info(c->cl, &c->players, &c->slot, &c->delay, &c->K);
        ((rat_fn)X(c->inst, "retro_pt_link_replay_attach"))(c->slot, c->players);
        c->started = 1;
        if (!tplay) tplay = now_s();
      }
      uint32_t rf;
      const uint8_t *st, *ls;
      size_t sn, ln;
      if (pth_client_resync(c->cl, &rf, &st, &sn, &ls, &ln)) {
        if (!((ld_fn)X(c->inst, "retro_gpsp_twin_load"))(st, sn) || !((lss_fn)X(c->inst, "retro_pt_link_state_set"))(ls, ln)) {
          c->bad = 1;
        }
        c->frame = rf + 1;
        for (uint32_t f = pth_client_next_input(c->cl); f < c->frame + c->delay; f++)
          pth_client_input(c->cl, f, pad(c->slot, f, c->delay));
        fprintf(stderr, "console %u: resync to the end of frame %u\n", s, rf);
      }
      const uint8_t *tx;
      size_t tn;
      if (!pth_client_transcript(c->cl, c->frame, &tx, &tn)) continue;     /* waits only for its transcript */
      ((feed_fn)X(c->inst, "retro_pt_link_feed"))(tx, tn);
      be->set_input(c->inst, 0, pad(c->slot, c->frame, c->delay));
      be->run(c->inst);
      int e = 0;
      uint64_t recs;
      size_t left = ((fst_fn)X(c->inst, "retro_pt_link_feed_status"))(&e, &recs);
      if ((e || left) && !c->bad) { fprintf(stderr, "console %u frame %u: transcript err %d left %zu\n", s, c->frame, e, left); c->bad = 1; }
      if (corrupt_at >= 0 && s == 0 && c->frame == (uint32_t)corrupt_at) {
        uint8_t *ram = ((md_fn)X(c->inst, "retro_get_memory_data"))(RETRO_MEMORY_SYSTEM_RAM);
        if (ram) ram[0x3F000] ^= 0x5A;               /* a byte the ROM does not use: only the hash notices */
      }
      if (pth_client_next_input(c->cl) == c->frame + c->delay)
        pth_client_input(c->cl, c->frame + c->delay, pad(c->slot, c->frame + c->delay, c->delay));
      if ((c->frame + 1) % c->K == 0) {
        pth_client_hash(c->cl, c->frame, ((hash_fn)X(c->inst, "retro_gpsp_twin_hash"))());
        c->hashes++;
      }
      c->frame++;
      progress = 1;
      if (c->frame >= frames) { c->done = 1; done++; }
    }
    if (!progress) {
      for (unsigned s = 0; s < n; s++) if (!C[s].done) pth_client_poll(C[s].cl, 1);
    }
  }
  const double dt = now_s() - (tplay ? tplay : t0);
  struct pth_player_stats ps[4];
  int k = pth_host_stats(H, ps, 4);
  unsigned srv_resyncs = 0;
  for (int i = 0; i < k; i++) srv_resyncs += ps[i].resyncs;
  int bad = 0;
  for (unsigned s = 0; s < n; s++) {
    if (C[s].bad) bad = 1;
    printf("console %u: frames %u hashes %u%s\n", s, C[s].frame, C[s].hashes, C[s].bad ? " BAD" : "");
  }
  printf("room_loop: players=%u frames=%u delay=%d %.0f fps per console (all consoles + server on one PC), "
         "server resyncs %u, refused %d%s%s\n", n, frames, D, frames / dt, srv_resyncs, refused_seen,
         refused_seen ? ": " : "", last_refusal);
  pth_host_stop(H);
  pthread_join(th, NULL);
  for (unsigned s = 0; s < n; s++) pth_client_free(C[s].cl);
  if (refused_seen) printf("RESULT room_loop=REFUSED\n");
  else if (bad || done < n) printf("RESULT room_loop=FAIL\n");
  else if (corrupt_at >= 0 && !srv_resyncs) printf("RESULT room_loop=FAIL corruption not resynchronized\n");
  else if (corrupt_at < 0 && srv_resyncs) printf("RESULT room_loop=FAIL unexpected resync\n");
  else printf("RESULT room_loop=PASS\n");
  return 0;
}
