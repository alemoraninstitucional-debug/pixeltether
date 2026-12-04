/* PixelTether test frontend: loads a libretro core, runs N frames and checks
 * the Multi-Play log written by tests/roms/linktest.s on the visible GBA.
 * Core options come from environment variables OPT_<key>=<value>. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>
#include "libretro.h"

static void *core;
#define SYM(r, n, a) r (*n) a = (r (*) a)dlsym(core, #n)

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
    char name[256];
    snprintf(name, sizeof(name), "OPT_%s", v->key);
    v->value = getenv(name);
    return v->value != NULL;
  }
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    *(const char **)data = ".";
    return true;
  case RETRO_ENVIRONMENT_GET_PERF_INTERFACE: {
    struct retro_perf_callback *p = data;
    p->get_time_usec = now_us;   /* keep the core's dummies for the rest */
    return true;
  }
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
    return true;
  default:
    return false;
  }
}
static void video(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void audio(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t batch(const int16_t *d, size_t n) { (void)d; return n; }
static void poll(void) {}
static int16_t input(unsigned a, unsigned b, unsigned c, unsigned d) { (void)a; (void)b; (void)c; (void)d; return 0; }

static uint64_t fnv(const uint8_t *p, size_t n)
{
  uint64_t h = 0xcbf29ce484222325ULL;
  while (n--) { h ^= *p++; h *= 0x100000001b3ULL; }
  return h;
}

int main(int argc, char **argv)
{
  if (argc < 4) {
    fprintf(stderr, "usage: %s core.so rom.gba frames\n", argv[0]);
    return 2;
  }
  core = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
  if (!core) { fprintf(stderr, "dlopen: %s\n", dlerror()); return 2; }
  SYM(void, retro_set_environment, (retro_environment_t));
  SYM(void, retro_set_video_refresh, (retro_video_refresh_t));
  SYM(void, retro_set_audio_sample, (retro_audio_sample_t));
  SYM(void, retro_set_audio_sample_batch, (retro_audio_sample_batch_t));
  SYM(void, retro_set_input_poll, (retro_input_poll_t));
  SYM(void, retro_set_input_state, (retro_input_state_t));
  SYM(void, retro_init, (void));
  SYM(void, retro_deinit, (void));
  SYM(void, retro_run, (void));
  SYM(bool, retro_load_game, (const struct retro_game_info *));
  SYM(void, retro_unload_game, (void));
  SYM(void *, retro_get_memory_data, (unsigned));
  SYM(uint64_t, retro_gpsp_twin_hash, (void));

  retro_set_environment(env);
  retro_set_video_refresh(video);
  retro_set_audio_sample(audio);
  retro_set_audio_sample_batch(batch);
  retro_set_input_poll(poll);
  retro_set_input_state(input);
  retro_init();
  struct retro_game_info gi = { argv[2], NULL, 0, NULL };
  if (!retro_load_game(&gi)) { fprintf(stderr, "load failed\n"); return 2; }

  const int frames = atoi(argv[3]);
  const int cycles = getenv("CYCLES") ? atoi(getenv("CYCLES")) : 1;
  int rc = 0;
  for (int cyc = 0; cyc < cycles; cyc++) {
    retro_time_t t0 = now_us();
    /* PACE=1: run at ~59.73 fps like a real frontend (sleep until the next
     * frame deadline) to measure idle behaviour / CPU use. */
    const int pace = getenv("PACE") != NULL;
    for (int f = 0; f < frames; f++) {
      retro_run();
      if (pace) {
        const retro_time_t due = t0 + (retro_time_t)(f + 1) * 16742;
        const retro_time_t now = now_us();
        if (due > now)
          usleep((useconds_t)(due - now));
      }
    }
    retro_time_t t1 = now_us();

    const uint8_t *ram = retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM);
    uint32_t id = *(const uint32_t *)(ram + 0);
    uint32_t count = *(const uint32_t *)(ram + 4);
    uint32_t bad = 0, checked = count < 4096 ? count : 4096;
    for (uint32_t n = 1; n <= checked; n++) {
      const uint16_t *e = (const uint16_t *)(ram + 0x10 + (n - 1) * 8);
      uint16_t w0 = 0xA000 | ((n - 1) & 0xFFF), w1 = 0xE000 | ((n - 1) & 0xFFF);
      if (e[0] != w0 || e[1] != w1 || e[2] != 0xFFFF || e[3] != 0xFFFF) {
        if (bad < 5)
          fprintf(stderr, "  entry %u: %04x %04x %04x %04x (want %04x %04x ffff ffff)\n",
                  n, e[0], e[1], e[2], e[3], w0, w1);
        bad++;
      }
    }
    printf("cycle=%d id=%u transfers=%u checked=%u bad=%u ewram_fnv=%016llx state_hash=%016llx frames=%d ms=%.1f fps=%.1f\n",
           cyc, id, count, checked, bad, (unsigned long long)fnv(ram, 0x40000),
           (unsigned long long)(retro_gpsp_twin_hash ? retro_gpsp_twin_hash() : 0),
           frames, (t1 - t0) / 1000.0, frames * 1e6 / (double)(t1 - t0));
    if (bad || !count)
      rc = 1;
    if (getenv("DUMP_STATE")) {
      SYM(size_t, retro_gpsp_twin_state_size, (void));
      SYM(bool, retro_gpsp_twin_save, (void *, size_t));
      size_t n = retro_gpsp_twin_state_size();
      void *buf = malloc(n);
      if (buf && retro_gpsp_twin_save(buf, n)) {
        FILE *f = fopen(getenv("DUMP_STATE"), "wb");
        if (f) { fwrite(buf, 1, n, f); fclose(f); }
      }
      free(buf);
    }
  }
  retro_unload_game();
  retro_deinit();
  dlclose(core);
  return rc;
}
