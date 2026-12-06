/* bench_state: cost of one emulated frame vs one gpSP savestate (serialize / unserialize), the price of
 * every rollback. Usage: bench_state <core.so> <rom.gba> [frames] */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "libretro.h"

static double now_us(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec * 1e6 + ts.tv_nsec / 1e3; }
static bool env(unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY: case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY: *(const char **)data = "."; return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = data;
    if (!strcmp(v->key, "gpsp_drc")) { v->value = getenv("DRC") ? getenv("DRC") : "enabled"; return true; }
    if (!strcmp(v->key, "gpsp_bios")) { v->value = "builtin"; return true; }
    return false; }
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: return true;
  default: return false;
  }
}
static void video(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void sample(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t batch(const int16_t *d, size_t f) { (void)d; return f; }
static void poll_cb(void) {}
static int16_t input(unsigned a, unsigned b, unsigned c, unsigned d) { (void)a; (void)b; (void)c; (void)d; return 0; }

int main(int argc, char **argv)
{
  if (argc < 3) return 2;
  int frames = argc > 3 ? atoi(argv[3]) : 600;
  void *h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
  if (!h) { fprintf(stderr, "%s\n", dlerror()); return 2; }
#define F(n) __typeof__(&n) p_##n = (__typeof__(&n))dlsym(h, #n)
  F(retro_set_environment); F(retro_set_video_refresh); F(retro_set_audio_sample); F(retro_set_audio_sample_batch);
  F(retro_set_input_poll); F(retro_set_input_state); F(retro_init); F(retro_load_game); F(retro_run);
  F(retro_serialize_size); F(retro_serialize); F(retro_unserialize);
  p_retro_set_environment(env); p_retro_set_video_refresh(video); p_retro_set_audio_sample(sample);
  p_retro_set_audio_sample_batch(batch); p_retro_set_input_poll(poll_cb); p_retro_set_input_state(input);
  p_retro_init();
  static unsigned char rom[32 << 20];
  FILE *f = fopen(argv[2], "rb"); size_t n = fread(rom, 1, sizeof(rom), f); fclose(f);
  struct retro_game_info gi = { argv[2], rom, n, NULL };
  if (!p_retro_load_game(&gi)) { fprintf(stderr, "load failed\n"); return 3; }
  for (int i = 0; i < 120; i++) p_retro_run();
  double t0 = now_us();
  for (int i = 0; i < frames; i++) p_retro_run();
  double fr = (now_us() - t0) / frames;
  size_t sz = p_retro_serialize_size();
  void *buf = malloc(sz);
  const int K = 200;
  t0 = now_us();
  for (int i = 0; i < K; i++) p_retro_serialize(buf, sz);
  double ser = (now_us() - t0) / K;
  t0 = now_us();
  for (int i = 0; i < K; i++) { p_retro_unserialize(buf, sz); p_retro_run(); }
  double unrun = (now_us() - t0) / K;
  printf("frame_us=%.0f state_bytes=%zu serialize_us=%.0f unserialize_plus_frame_us=%.0f unserialize_us~=%.0f\n",
         fr, sz, ser, unrun, unrun - fr);
  return 0;
}
