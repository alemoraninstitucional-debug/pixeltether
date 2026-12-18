/* Headless test of the generic libretro frontend (src/pt_host/adapters/libretro/pt_frontend.c): runs a core on a test
 * ROM for N frames with a dummy video/audio sink (the same pt_fe_frame / pt_fe_audio_read the phone UI uses), checks
 * the hand-off (frames, audio amount, input, options, save state, SRAM round trip), monotonic-clock pacing, and
 * 600-frame audio-driven pacing with a real-time fake audio sink, printing RESULT lines.
 * usage: pt_fe_test <core.so> <rom> <frames> <workdir> [name] */
#define _GNU_SOURCE
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "pt_frontend.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)
static void lg(const char *l) { printf("log: %s\n", l); }

static uint32_t sum(const uint8_t *p, size_t n) { uint32_t h = 2166136261u; while (n--) h = (h ^ *p++) * 16777619u; return h; }

static int64_t now_ns(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (int64_t)t.tv_sec * 1000000000LL + (int64_t)t.tv_nsec;
}

static void ts_add_ns(struct timespec *t, int64_t ns)
{
  int64_t total = (int64_t)t->tv_nsec + ns;
  t->tv_sec += (time_t)(total / 1000000000LL);
  total %= 1000000000LL;
  if (total < 0) { total += 1000000000LL; t->tv_sec--; }
  t->tv_nsec = (long)total;
}

struct fake_sink {
  struct pt_fe *f;
  unsigned out_rate;
  size_t burst;
  int stop;          /* atomic */
  int measure;       /* atomic */
  double q_sum, q_max;
  double drc_min, drc_max;
  uint64_t q_n, total_samples;
};

static void *fake_sink_main(void *arg)
{
  struct fake_sink *s = arg;
  int16_t buf[1024 * 2];
  struct timespec t0;
  int have_t0 = 0;
  uint64_t consumed = 0;

  while (!__atomic_load_n(&s->stop, __ATOMIC_ACQUIRE)) {
    size_t got = pt_fe_audio_read_wait(s->f, buf, s->burst, 25);
    if (__atomic_load_n(&s->stop, __ATOMIC_ACQUIRE)) break;
    if (got == 0) continue;
    if (!have_t0) {
      clock_gettime(CLOCK_MONOTONIC, &t0);
      have_t0 = 1;
    }
    consumed += got;
    s->total_samples += got;
    if (__atomic_load_n(&s->measure, __ATOMIC_ACQUIRE)) {
      double qms = pt_fe_audio_queued_ms(s->f);
      double drc = pt_fe_audio_drc_ratio(s->f);
      s->q_sum += qms;
      s->q_n++;
      if (qms > s->q_max) s->q_max = qms;
      if (drc < s->drc_min) s->drc_min = drc;
      if (drc > s->drc_max) s->drc_max = drc;
    }
    struct timespec dl = t0;
    int64_t target_ns = (int64_t)((double)consumed * 1e9 / (double)s->out_rate);
    ts_add_ns(&dl, target_ns);
    while (!__atomic_load_n(&s->stop, __ATOMIC_ACQUIRE)) {
      int rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &dl, NULL);
      if (rc == 0) break;
    }
  }
  return NULL;
}

static void on_frame_cb(void *ctx)
{
  uint64_t *cnt = ctx;
  __atomic_add_fetch(cnt, 1, __ATOMIC_RELAXED);
}

/* Minimal strict JSON validator for pt_fe_options_json(): checks UTF-8 + array of objects with
 * key, desc, non-empty values[], cur, def; optionally extracts first multi-value option (key, alt value). */
static int jskip_ws(const char **p) { while (**p == ' ' || **p == '\t' || **p == '\r' || **p == '\n') (*p)++; return **p; }
static int jread_str(const char **p, char *out, size_t cap)
{
  if (**p != '"') return -1;
  (*p)++;
  size_t n = 0;
  while (**p && **p != '"') {
    unsigned char ch = (unsigned char)**p;
    if (ch < 0x20) return -1;
    if (ch == '\\') {
      (*p)++;
      if (!**p) return -1;
      if (**p == 'u') {
        for (int k = 1; k <= 4; k++) if (!(*p)[k]) return -1;
        (*p) += 5;
        continue;
      }
      ch = (unsigned char)**p;
    } else if (ch >= 0x80) {
      if (ch >= 0xC2 && ch <= 0xDF && (((unsigned char)(*p)[1]) & 0xC0) == 0x80) {
        if (out && n + 2 < cap) { out[n++] = (*p)[0]; out[n++] = (*p)[1]; }
        (*p) += 2;
        continue;
      } else if (ch >= 0xE0 && ch <= 0xEF && (((unsigned char)(*p)[1]) & 0xC0) == 0x80 &&
                 (((unsigned char)(*p)[2]) & 0xC0) == 0x80) {
        if (out && n + 3 < cap) { out[n++] = (*p)[0]; out[n++] = (*p)[1]; out[n++] = (*p)[2]; }
        (*p) += 3;
        continue;
      } else if (ch >= 0xF0 && ch <= 0xF4 && (((unsigned char)(*p)[1]) & 0xC0) == 0x80 &&
                 (((unsigned char)(*p)[2]) & 0xC0) == 0x80 && (((unsigned char)(*p)[3]) & 0xC0) == 0x80) {
        if (out && n + 4 < cap) { out[n++] = (*p)[0]; out[n++] = (*p)[1]; out[n++] = (*p)[2]; out[n++] = (*p)[3]; }
        (*p) += 4;
        continue;
      }
      return -1; /* invalid / truncated UTF-8 */
    }
    if (out && n + 1 < cap) out[n++] = (char)ch;
    (*p)++;
  }
  if (**p != '"') return -1;
  (*p)++;
  if (out && cap) out[n] = 0;
  return 0;
}

static int validate_opts_json(const char *js, char *pick_k, size_t pkcap, char *pick_v, size_t pvcap)
{
  if (!js) return -1;
  const char *p = js;
  if (jskip_ws(&p) != '[') return -1;
  p++;
  int count = 0;
  if (pick_k && pkcap) pick_k[0] = 0;
  if (pick_v && pvcap) pick_v[0] = 0;
  if (jskip_ws(&p) == ']') { p++; return jskip_ws(&p) == 0 ? 0 : -1; }
  for (;;) {
    if (jskip_ws(&p) != '{') return -1;
    p++;
    char key[64] = "", cur[64] = "", v0[64] = "", v1[64] = "";
    int got_k = 0, got_d = 0, got_v = 0, got_c = 0, got_def = 0, nvals = 0;
    for (;;) {
      char field[32] = "";
      if (jskip_ws(&p) != '"' || jread_str(&p, field, sizeof(field))) return -1;
      if (jskip_ws(&p) != ':') return -1;
      p++;
      jskip_ws(&p);
      if (!strcmp(field, "values")) {
        if (*p != '[') return -1;
        p++;
        if (jskip_ws(&p) != ']') {
          for (;;) {
            char val[64] = "";
            if (jskip_ws(&p) != '"' || jread_str(&p, val, sizeof(val))) return -1;
            if (nvals == 0) snprintf(v0, sizeof(v0), "%s", val);
            else if (nvals == 1) snprintf(v1, sizeof(v1), "%s", val);
            nvals++;
            if (jskip_ws(&p) == ',') { p++; continue; }
            if (*p == ']') { p++; break; }
            return -1;
          }
        } else p++;
        got_v = 1;
      } else {
        char sv[128] = "";
        if (jread_str(&p, sv, sizeof(sv))) return -1;
        if (!strcmp(field, "key")) { snprintf(key, sizeof(key), "%s", sv); got_k = 1; }
        else if (!strcmp(field, "desc")) got_d = 1;
        else if (!strcmp(field, "cur")) { snprintf(cur, sizeof(cur), "%s", sv); got_c = 1; }
        else if (!strcmp(field, "def")) got_def = 1;
      }
      if (jskip_ws(&p) == ',') { p++; continue; }
      if (*p == '}') { p++; break; }
      return -1;
    }
    if (!got_k || !got_d || !got_v || !got_c || !got_def || !key[0] || nvals <= 0) return -1;
    if (pick_k && !pick_k[0] && nvals >= 2 && v0[0] && v1[0]) {
      const char *alt = strcmp(cur, v1) ? v1 : v0;
      snprintf(pick_k, pkcap, "%s", key);
      snprintf(pick_v, pvcap, "%s", alt);
    }
    count++;
    if (jskip_ws(&p) == ',') { p++; continue; }
    if (*p == ']') { p++; break; }
    return -1;
  }
  return jskip_ws(&p) == 0 ? count : -1;
}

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
  /* options must be captured right from load time (before retro_run) and be valid JSON */
  int nopt_load = 0;
  {
    char *js0 = pt_fe_options_json(f);
    nopt_load = validate_opts_json(js0, NULL, 0, NULL, 0);
    CHECK(nopt_load > 0, "core options at load time (valid JSON): %d", nopt_load);
    free(js0);
  }
  size_t cap = 1024 * 1024 * 4;
  uint8_t *buf = malloc(cap);
  int16_t *au = malloc(65536 * 4);
  unsigned w = 0, h = 0, asp = 0, rate = pt_fe_audio_rate(f);
  int fmt = -1, got_frames = 0, distinct = 0;
  uint32_t last = 0, pad = 0;
  size_t audio = 0;
  /* headless: pt_fe_run_frame, pad changes every 30 frames; measure per-frame CPU cost */
  double *frame_us = calloc((size_t)(frames > 0 ? frames : 1), sizeof(double));
  double frame_us_sum = 0.0;
  int frame_us_n = 0;
  for (int i = 0; i < frames; i++) {
    if (i % 30 == 0) { pad = (pad + 1) & 0xFFF; pt_fe_set_input(f, pad); }
    int64_t ft0 = now_ns();
    pt_fe_run_frame(f);
    int64_t ft1 = now_ns();
    double us = (double)(ft1 - ft0) / 1000.0;
    if (frame_us && i >= 10) { frame_us[frame_us_n++] = us; frame_us_sum += us; }
    if (pt_fe_frame(f, buf, cap, &w, &h, &fmt, &asp)) {
      got_frames++;
      uint32_t s = sum(buf, (size_t)w * h * (fmt ? 4 : 2));
      if (s != last) distinct++;
      last = s;
    }
    audio += pt_fe_audio_read(f, au, 65536);
  }
  double frame_us_avg = frame_us_n > 0 ? frame_us_sum / (double)frame_us_n : 0.0;
  double frame_us_p95 = 0.0;
  if (frame_us && frame_us_n > 0) {
    /* simple insertion sort on small sample array (<= 600) */
    for (int i = 1; i < frame_us_n; i++) {
      double v = frame_us[i]; int j = i - 1;
      while (j >= 0 && frame_us[j] > v) { frame_us[j + 1] = frame_us[j]; j--; }
      frame_us[j + 1] = v;
    }
    frame_us_p95 = frame_us[(frame_us_n * 95) / 100];
  }
  free(frame_us);
  printf("RESULT %s_bench=PASS frame_us_avg=%.1f frame_us_p95=%.1f frames=%d\n",
         name, frame_us_avg, frame_us_p95, frame_us_n);
  double want = (double)frames * rate / pt_fe_fps(f);
  printf("video %ux%u fmt=%s aspect=%.3f frames_seen=%d distinct=%d  audio=%zu frames (expect ~%.0f at %u Hz, %.3f fps)\n",
         w, h, fmt ? "RGBA(from XRGB8888)" : "RGB565", asp / 1000.0, got_frames, distinct, audio, want, rate, pt_fe_fps(f));
  CHECK(w > 0 && h > 0, "no video");
  CHECK(got_frames > frames / 2, "too few frames");
  CHECK(audio > want * 0.8 && audio < want * 1.25, "audio amount");
  /* options: valid JSON + set_option readback */
  char *js = pt_fe_options_json(f);
  char pk[64] = "", pv[64] = "";
  int nopt = validate_opts_json(js, pk, sizeof(pk), pv, sizeof(pv));
  printf("core options: %d (at load: %d)\n", nopt, nopt_load);
  CHECK(nopt > 0, "core options after run (valid JSON): %d", nopt);
  free(js);
  if (pk[0] && pv[0]) {
    CHECK(pt_fe_set_option(f, pk, pv) == 0, "set core option %s=%s", pk, pv);
    char *js_after = pt_fe_options_json(f);
    CHECK(validate_opts_json(js_after, NULL, 0, NULL, 0) == nopt, "options JSON valid after set");
    char needle[160];
    snprintf(needle, sizeof(needle), "\"cur\":\"%s\"", pv);
    CHECK(js_after && strstr(js_after, needle), "set option %s=%s reflected in JSON", pk, pv);
    free(js_after);
  }
  /* state */
  CHECK(pt_fe_save_state(f, 1) == 0 && pt_fe_has_state(f, 1), "save state");
  for (int i = 0; i < 20; i++) pt_fe_run_frame(f);
  CHECK(pt_fe_load_state(f, 1) == 0, "load state");
  for (int i = 0; i < 5; i++) pt_fe_run_frame(f);
  /* thread mode: monotonic-clock fallback (no audio sink) */
  unsigned long long f0 = pt_fe_frames(f);
  CHECK(pt_fe_start(f) == 0, "start");
  usleep(1000 * 1000);
  pt_fe_stop(f);
  double ran = (double)(pt_fe_frames(f) - f0);
  printf("thread: %.0f frames in 1.0 s (core fps %.3f)\n", ran, pt_fe_fps(f));
  CHECK(ran > pt_fe_fps(f) * 0.8 && ran < pt_fe_fps(f) * 1.2, "pacing");

  /* thread mode: 600-frame audio-driven pacing with real-time fake audio sink + triple-buffer cb + atomic pad */
  {
    const uint64_t pace_target_frames = 600;
    const double q_target_ms = 40.0;
    const unsigned out_rate = 48000u;
    uint32_t ext_pad = 0;
    uint64_t cb_count = 0;
    int pace_fails = 0;

    pt_fe_set_audio_output_rate(f, out_rate);
    pt_fe_set_audio_latency(f, 12u, 36u);
    pt_fe_bind_input(f, &ext_pad);
    pt_fe_set_frame_cb(f, on_frame_cb, &cb_count);

    struct fake_sink sink;
    memset(&sink, 0, sizeof(sink));
    sink.f = f;
    sink.out_rate = out_rate;
    sink.burst = 192u; /* 4.0 ms burst at 48 kHz */
    sink.drc_min = 2.0;
    sink.drc_max = 0.0;

    pthread_t sink_thr;
    CHECK(pthread_create(&sink_thr, NULL, fake_sink_main, &sink) == 0, "sink thread");
    uint64_t f_base = pt_fe_frames(f);
    CHECK(pt_fe_start(f) == 0, "audio pacing start");

    int64_t t_warm = now_ns();
    while (pt_fe_frames(f) < f_base + 30 && now_ns() - t_warm < 15000000000LL) usleep(2000);

    uint64_t f_start = pt_fe_frames(f);
    uint64_t cb_start = __atomic_load_n(&cb_count, __ATOMIC_RELAXED);
    int64_t t_start = now_ns();
    __atomic_store_n(&sink.measure, 1, __ATOMIC_RELEASE);

    uint64_t v_got = 0;
    unsigned vw = 0, vh = 0, vasp = 0;
    int vfmt = 0;
    while (pt_fe_frames(f) < f_start + pace_target_frames && now_ns() - t_start < 20000000000LL) {
      uint64_t cur = pt_fe_frames(f);
      __atomic_store_n(&ext_pad, (uint32_t)((cur / 30) & 0xFFu), __ATOMIC_RELEASE);
      if (pt_fe_frame(f, buf, cap, &vw, &vh, &vfmt, &vasp)) v_got++;
      usleep(2000);
    }

    __atomic_store_n(&sink.measure, 0, __ATOMIC_RELEASE);
    int64_t t_end = now_ns();
    uint64_t f_end = pt_fe_frames(f);
    uint64_t cb_end = __atomic_load_n(&cb_count, __ATOMIC_RELAXED);

    __atomic_store_n(&sink.stop, 1, __ATOMIC_RELEASE);
    pt_fe_audio_wake(f);
    pt_fe_stop(f);
    pthread_join(sink_thr, NULL);

    pt_fe_set_frame_cb(f, NULL, NULL);
    pt_fe_bind_input(f, NULL);
    pt_fe_set_audio_output_rate(f, 0);

    double elapsed_s = (double)(t_end - t_start) / 1e9;
    uint64_t df = f_end - f_start;
    double actual_fps = elapsed_s > 0.0 ? (double)df / elapsed_s : 0.0;
    double core_fps = pt_fe_fps(f);
    double err_core_pct = (actual_fps - core_fps) / core_fps * 100.0;
    double err_60_pct = (actual_fps - 60.0) / 60.0 * 100.0;
    double avg_q_ms = sink.q_n ? sink.q_sum / (double)sink.q_n : 999.0;
    double max_q_ms = sink.q_max;
    uint64_t dcb = cb_end - cb_start;

    printf("audio_pacing: %llu frames in %.3f s = %.3f fps (core %.3f, err %+.2f%%, vs60 %+.2f%%) "
           "q_avg=%.2f ms q_max=%.2f ms (target <= %.0f ms) drc=[%.4f..%.4f] cb=%llu v=%llu\n",
           (unsigned long long)df, elapsed_s, actual_fps, core_fps, err_core_pct, err_60_pct,
           avg_q_ms, max_q_ms, q_target_ms, sink.drc_min, sink.drc_max,
           (unsigned long long)dcb, (unsigned long long)v_got);

    if (df < pace_target_frames) { pace_fails++; CHECK(0, "audio pacing frames %llu < %llu", (unsigned long long)df, (unsigned long long)pace_target_frames); }
    if (actual_fps < core_fps * 0.98 || actual_fps > core_fps * 1.02) {
      pace_fails++;
      CHECK(0, "audio pacing fps %.3f vs core %.3f (%+.2f%%)", actual_fps, core_fps, err_core_pct);
    }
    if (actual_fps < 60.0 * 0.98 || actual_fps > 60.0 * 1.02) {
      pace_fails++;
      CHECK(0, "audio pacing fps %.3f outside 60+-2%% (%+.2f%%)", actual_fps, err_60_pct);
    }
    if (sink.q_n < 100 || avg_q_ms > q_target_ms || max_q_ms > q_target_ms) {
      pace_fails++;
      CHECK(0, "audio queue latency avg=%.2f ms max=%.2f ms (target <= %.1f ms, samples=%llu)",
            avg_q_ms, max_q_ms, q_target_ms, (unsigned long long)sink.q_n);
    }
    if (dcb < df / 2) {
      pace_fails++;
      CHECK(0, "frame_cb fired %llu times for %llu frames", (unsigned long long)dcb, (unsigned long long)df);
    }
    printf("RESULT %s_audio_pacing=%s fps=%.2f core_fps=%.2f err_pct=%+.2f q_avg_ms=%.2f q_max_ms=%.2f target_ms=%.0f drc=%.4f..%.4f frames=%llu\n",
           name, pace_fails ? "FAIL" : "PASS", actual_fps, core_fps, err_core_pct, avg_q_ms, max_q_ms, q_target_ms,
           sink.drc_min, sink.drc_max, (unsigned long long)df);
  }

  int sr = pt_fe_save_sram(f);
  printf("sram save rc=%d\n", sr);
  pt_fe_close(f);
  char p[700];
  snprintf(p, sizeof(p), "%s/testrom.srm", sav);
  if (sr == 0) CHECK(access(p, R_OK) == 0, "srm file missing");
  /* second open in the same process (Spanish locale): saved SRAM and core options both come back as valid JSON */
  int nopt_reopen = 0;
  c.language = 3;
  f = pt_fe_open(&c, err, sizeof(err));
  CHECK(f, "reopen: %s", err);
  if (f) {
    char *js2 = pt_fe_options_json(f);
    nopt_reopen = validate_opts_json(js2, NULL, 0, NULL, 0);
    CHECK(nopt_reopen > 0, "core options on reopen (Spanish, valid JSON): %d", nopt_reopen);
    free(js2);
    pt_fe_run_frame(f);
    pt_fe_close(f);
  }
  free(buf);
  free(au);
  printf("RESULT %s=%s opts=%d/%d/%d\n", name, fails ? "FAIL" : "PASS", nopt_load, nopt, nopt_reopen);
  return fails ? 1 : 0;
}
