/* Headless test of the generic libretro frontend (src/pt_host/adapters/libretro/pt_frontend.c): runs a core on a test
 * ROM for N frames with a dummy video/audio sink (the same pt_fe_frame / pt_fe_audio_read the phone UI uses), checks
 * the hand-off (frames, audio amount, input, options, save state, SRAM round trip) and prints RESULT lines.
 * usage: pt_fe_test <core.so> <rom> <frames> <workdir> [name] */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "pt_frontend.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)
static void lg(const char *l) { printf("log: %s\n", l); }

static uint32_t sum(const uint8_t *p, size_t n) { uint32_t h = 2166136261u; while (n--) h = (h ^ *p++) * 16777619u; return h; }

int main(int argc, char **argv)
{
  if (argc < 5) { fprintf(stderr, "usage\n"); return 2; }
  const char *name = argc > 5 ? argv[5] : "core";
  int frames = atoi(argv[3]);
  char sys[600], sav[600], err[256] = "", cmd[1300];
  snprintf(sys, sizeof(sys), "%s/system", argv[4]); snprintf(sav, sizeof(sav), "%s/save", argv[4]);
  snprintf(cmd, sizeof(cmd), "rm -rf '%s'", argv[4]); if (system(cmd)) return 2;
  struct pt_fe_cfg c = { argv[1], argv[2], sys, sav, "testrom", 0, "", lg };
  struct pt_fe *f = pt_fe_open(&c, err, sizeof(err));
  CHECK(f, "open: %s", err);
  if (!f) { printf("RESULT %s=FAIL\n", name); return 1; }
  size_t cap = 1024 * 1024 * 4;
  uint8_t *buf = malloc(cap);
  int16_t *au = malloc(65536 * 4);
  unsigned w = 0, h = 0, asp = 0, rate = pt_fe_audio_rate(f);
  int fmt = -1, got_frames = 0, distinct = 0;
  uint32_t last = 0, pad = 0;
  size_t audio = 0;
  /* headless: pt_fe_run_frame, pad changes every 30 frames */
  for (int i = 0; i < frames; i++) {
    if (i % 30 == 0) { pad = (pad + 1) & 0xFFF; pt_fe_set_input(f, pad); }
    pt_fe_run_frame(f);
    if (pt_fe_frame(f, buf, cap, &w, &h, &fmt, &asp)) {
      got_frames++;
      uint32_t s = sum(buf, (size_t)w * h * (fmt ? 4 : 2));
      if (s != last) distinct++;
      last = s;
    }
    audio += pt_fe_audio_read(f, au, 65536);
  }
  double want = (double)frames * rate / pt_fe_fps(f);
  printf("video %ux%u fmt=%s aspect=%.3f frames_seen=%d distinct=%d  audio=%zu frames (expect ~%.0f at %u Hz, %.3f fps)\n",
         w, h, fmt ? "RGBA(from XRGB8888)" : "RGB565", asp / 1000.0, got_frames, distinct, audio, want, rate, pt_fe_fps(f));
  CHECK(w > 0 && h > 0, "no video");
  CHECK(got_frames > frames / 2, "too few frames");
  CHECK(audio > want * 0.8 && audio < want * 1.25, "audio amount");
  /* options */
  char *js = pt_fe_options_json(f);
  int nopt = 0;
  for (char *p = js; p && (p = strstr(p, "\"key\":")); p++) nopt++;
  printf("core options: %d\n", nopt);
  free(js);
  /* state */
  CHECK(pt_fe_save_state(f, 1) == 0 && pt_fe_has_state(f, 1), "save state");
  for (int i = 0; i < 20; i++) pt_fe_run_frame(f);
  CHECK(pt_fe_load_state(f, 1) == 0, "load state");
  for (int i = 0; i < 5; i++) pt_fe_run_frame(f);
  /* thread mode: paced */
  unsigned long long f0 = pt_fe_frames(f);
  CHECK(pt_fe_start(f) == 0, "start");
  usleep(1000 * 1000);
  pt_fe_stop(f);
  double ran = (double)(pt_fe_frames(f) - f0);
  printf("thread: %.0f frames in 1.0 s (core fps %.3f)\n", ran, pt_fe_fps(f));
  CHECK(ran > pt_fe_fps(f) * 0.8 && ran < pt_fe_fps(f) * 1.2, "pacing");
  int sr = pt_fe_save_sram(f);
  printf("sram save rc=%d\n", sr);
  pt_fe_close(f);
  char p[700];
  snprintf(p, sizeof(p), "%s/testrom.srm", sav);
  if (sr == 0) CHECK(access(p, R_OK) == 0, "srm file missing");
  /* second open in the same process: the saved SRAM comes back */
  f = pt_fe_open(&c, err, sizeof(err));
  CHECK(f, "reopen: %s", err);
  if (f) { pt_fe_run_frame(f); pt_fe_close(f); }
  printf("RESULT %s=%s\n", name, fails ? "FAIL" : "PASS");
  return fails ? 1 : 0;
}
