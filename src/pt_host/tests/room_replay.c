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
static int diff_found, hash_diffs[MAXS], edited;

static const char *env_opt(void *ctx, const char *key)
{
  (void)ctx;
  char k[96];
  snprintf(k, sizeof(k), "PT_OPT_%s", key ? key : "");
  const char *v = getenv(k);
  if (!v && key && !strcmp(key, "gpsp_sound_rate")) v = "32768";     /* the phone app's default (pthost_jni.c) */
  return v;
}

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
  if (f < MAXF && !diff_found && !edited && !getenv("PT_NOCMP")) {
    const struct exp *e = &ex[s][f];
    const uint32_t crc = crc32b(capbuf[s] + 4, len);
    if ((e->has_n && e->len != len) || (e->has_c && e->crc != crc)) {
      printf("RESULT replay=DIFF slot=%u frame=%u cable: phone len %u crc %08x, pc len %zu crc %08x%s\n", s, f,
             e->len, e->crc, len, crc, s == local_slot ? " (the phone's own player)" : "");
      diff_found = 1;
    } else if (e->has_h && fhash[s] && (uint32_t)fhash[s]() != e->hash) {
      if (!hash_diffs[s]++)                  /* state differs: report the first one, keep looking for the cable */
        printf("note: slot %u state hash differs first at frame %u (phone %08x, pc %08x)%s\n", s, f, e->hash,
               (uint32_t)fhash[s](), s == local_slot ? " (the phone's own player)" : "");
    }
    if (s == 0) frames_checked = f + 1;
  }
  {   /* PT_DUMP_DIR + PT_DUMP_EVERY: PPM frames of every slot, to see what the players saw */
    static const char *dd; static int de = -1;
    if (de < 0) { dd = getenv("PT_DUMP_DIR"); de = getenv("PT_DUMP_EVERY") ? atoi(getenv("PT_DUMP_EVERY")) : 0; }
    const uint16_t *px = NULL; unsigned w = 0, hh = 0; size_t pitch = 0;
    if (dd && de > 0 && f % (unsigned)de == 0 && be->video && be->video(inst[s], &px, &w, &hh, &pitch) == 1 && px) {
      char path[512];
      snprintf(path, sizeof(path), "%s/S%u_%06u.ppm", dd, s, f);
      FILE *o = fopen(path, "wb");
      if (o) {
        fprintf(o, "P6\n%u %u\n255\n", w, hh);
        for (unsigned y = 0; y < hh; y++)
          for (unsigned x = 0; x < w; x++) {
            unsigned v = px[y * pitch + x];
            uint8_t rgb[3] = { (uint8_t)((v >> 11) << 3), (uint8_t)(((v >> 5) & 63) << 2), (uint8_t)((v & 31) << 3) };
            fwrite(rgb, 1, 3, o);
          }
        fclose(o);
      }
    }
  }
  fhl[s](getenv("PT_DUMP_DIR") ? 0 : ((int)s == (int)local_slot ? 0 : 1));   /* dumps need every slot rendered */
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
  /* PT_SWAP=1 (2 players): run the recorded players on the other cable ends, same start states and inputs;
   * comparisons are off (the cable differs by design). Answers "would it link if the slots were the other way?" */
  const int swap = getenv("PT_SWAP") && nslots == 2;
  if (swap) {
    const uint8_t *t = st[0]; st[0] = st[1]; st[1] = t;
    uint32_t tn = stn[0]; stn[0] = stn[1]; stn[1] = tn;
    if (local_slot < 2) local_slot = 1 - local_slot;
    printf("swapped: recorded slot 0 runs as slot 1 and slot 1 as slot 0 (no comparison)\n");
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
    const unsigned s = swap && rec[p + 1] < 2 ? 1u - rec[p + 1] : rec[p + 1];
    const uint32_t f = be32(rec + p + 4), v = be32(rec + p + 8);
    if (s >= nslots) continue;
    if (swap && rec[p] != 'I') { if (rec[p] == 'C' && f > maxf) maxf = f; continue; }
    switch (rec[p]) {
    case 'I': {
      /* PT_CLEAR="slot:from:to:hexmask[,...]": what-if replays with some buttons removed (comparisons then stop
       * meaning anything after the first edited frame) */
      uint32_t vv = v;
      const char *cl = getenv("PT_CLEAR");
      while (cl && *cl) {
        unsigned cs, ca, cb, cm;
        if (sscanf(cl, "%u:%u:%u:%x", &cs, &ca, &cb, &cm) == 4 && cs == s && f >= ca && f < cb) vv &= ~cm;
        cl = strchr(cl, ',');
        if (cl) cl++;
      }
      if (vv != v) edited = 1;
      in[s][nin[s]].f = f; in[s][nin[s]].b = vv; nin[s]++;
      break;
    }
    case 'C': if (f < MAXF) { ex[s][f].crc = v; ex[s][f].has_c = 1; if (f > maxf) maxf = f; } break;
    case 'N': if (f < MAXF) { ex[s][f].len = v; ex[s][f].has_n = 1; } break;
    case 'H': if (f < MAXF) { ex[s][f].hash = v; ex[s][f].has_h = 1; } break;
    }
  }

  struct pth_lr_cfg lc = { 0, "/tmp", "gpsp", env_opt, NULL, NULL };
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
    if (be->set_headless) be->set_headless(inst[s], getenv("PT_DUMP_DIR") ? 0 : ((int)s == (int)local_slot ? 0 : 1), 1);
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
  for (unsigned s = 0; s < nslots; s++)
    if (hash_diffs[s]) printf("note: slot %u state hash differed at %d checks\n", s, hash_diffs[s]);
  if (!diff_found)
    printf("RESULT replay=MATCH frames=%u (recorded up to %u): the PC emulated exactly what the phone did\n",
           frames_checked, maxf + 1);
  pth_linked_finish(L);
  return diff_found ? 1 : 0;
}
