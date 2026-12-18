/* Restore-determinism check, no link involved: core A plays WARM frames,
 * saves state S and reloads it; core B (fresh, other namespace) loads the
 * same ROM and S. Both then run FRAMES frames with identical input and the
 * full state hash is compared every frame. Env: DRC, WARM, FRAMES, SERIAL. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include "libretro.h"

struct core {
  void *lib;
  void (*run)(void);
  bool (*save)(void *, size_t);
  bool (*load)(const void *, size_t);
  size_t (*size)(void);
  uint64_t (*hash)(void);
  uint32_t frame;
};
static struct core C[2];
static int cur;
static const char *drc = "enabled", *serial = "disabled";

static retro_time_t now_us(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (retro_time_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}
static bool env(unsigned cmd, void *data)
{
  switch (cmd) {
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = data;
    v->value = NULL;
    if (!strcmp(v->key, "gpsp_drc")) v->value = drc;
    else if (!strcmp(v->key, "gpsp_serial")) v->value = serial;
    else if (!strcmp(v->key, "gpsp_bios")) v->value = "builtin";
    return v->value != NULL;
  }
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY: *(const char **)data = "."; return true;
  case RETRO_ENVIRONMENT_GET_PERF_INTERFACE:
    ((struct retro_perf_callback *)data)->get_time_usec = now_us; return true;
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: return true;
  case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
    if (cur == 1 && getenv("AVOFF_B")) { *(int *)data = 0; return true; }
    return false;
  default: return false;
  }
}
static void video(const void *a, unsigned w, unsigned h, size_t p) { (void)a; (void)w; (void)h; (void)p; }
static void audio(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t batch(const int16_t *a, size_t n) { (void)a; return n; }
static void poll_cb(void) {}
static int16_t input(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  if (port || dev != RETRO_DEVICE_JOYPAD || idx || id >= 16) return 0;
  uint32_t x = (C[cur].frame / 5) * 2654435761u;
  x ^= x >> 13; x *= 0x5bd1e995; x ^= x >> 15;
  return (x & 0x0DFD) >> id & 1;
}

static void open_core(struct core *c, const char *so, const char *rom)
{
  c->lib = dlmopen(LM_ID_NEWLM, so, RTLD_NOW | RTLD_LOCAL);
  if (!c->lib) { fprintf(stderr, "%s\n", dlerror()); exit(2); }
#define F(r, n, a) r (*n) a = (r (*) a)dlsym(c->lib, #n)
  F(void, retro_set_environment, (retro_environment_t));
  F(void, retro_set_video_refresh, (retro_video_refresh_t));
  F(void, retro_set_audio_sample, (retro_audio_sample_t));
  F(void, retro_set_audio_sample_batch, (retro_audio_sample_batch_t));
  F(void, retro_set_input_poll, (retro_input_poll_t));
  F(void, retro_set_input_state, (retro_input_state_t));
  F(void, retro_init, (void));
  F(bool, retro_load_game, (const struct retro_game_info *));
#undef F
  c->run = (void (*)(void))dlsym(c->lib, "retro_run");
  c->save = (bool (*)(void *, size_t))dlsym(c->lib, "retro_gpsp_twin_save");
  c->load = (bool (*)(const void *, size_t))dlsym(c->lib, "retro_gpsp_twin_load");
  c->size = (size_t (*)(void))dlsym(c->lib, "retro_gpsp_twin_state_size");
  c->hash = (uint64_t (*)(void))dlsym(c->lib, "retro_gpsp_twin_hash");
  retro_set_environment(env);
  retro_set_video_refresh(video);
  retro_set_audio_sample(audio);
  retro_set_audio_sample_batch(batch);
  retro_set_input_poll(poll_cb);
  retro_set_input_state(input);
  retro_init();
  struct retro_game_info gi = { rom, NULL, 0, NULL };
  if (!retro_load_game(&gi)) { fprintf(stderr, "load failed\n"); exit(2); }
}

int main(int argc, char **argv)
{
  if (argc < 3) { fprintf(stderr, "usage: core.so rom.gba\n"); return 2; }
  if (getenv("DRC")) drc = getenv("DRC");
  if (getenv("SERIAL")) serial = getenv("SERIAL");
  const int warm = getenv("WARM") ? atoi(getenv("WARM")) : 600;
  const int frames = getenv("FRAMES") ? atoi(getenv("FRAMES")) : 600;
  open_core(&C[0], argv[1], argv[2]);
  cur = 0;
  for (int i = 0; i < warm; i++) { C[0].run(); C[0].frame++; }
  const size_t n = C[0].size();
  void *st = malloc(n);
  C[0].save(st, n);
  cur = 1;
  open_core(&C[1], argv[1], argv[2]);
  if (!(getenv("NORELOAD_A")) && !C[0].load(st, n)) { puts("A reload failed"); return 2; }
  if (!C[1].load(st, n)) { puts("B load failed"); return 2; }
  C[1].frame = C[0].frame;
  for (int f = 1; f <= frames; f++) {
    cur = 0; C[0].run(); C[0].frame++;
    cur = 1; C[1].run(); C[1].frame++;
    if (C[0].hash() != C[1].hash()) {
      printf("RESULT restore=FAIL first_diff_frame=%d (drc=%s warm=%d)\n", f, drc, warm);
      if (getenv("DUMP")) {
        FILE *fa = fopen("ra.bin", "wb"), *fb = fopen("rb.bin", "wb");
        C[0].save(st, n); fwrite(st, 1, n, fa); fclose(fa);
        C[1].save(st, n); fwrite(st, 1, n, fb); fclose(fb);
      }
      return 1;
    }
  }
  printf("RESULT restore=PASS frames=%d (drc=%s warm=%d)\n", frames, drc, warm);
  return 0;
}
