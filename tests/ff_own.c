/* L2 = fast forward in a frontend that has none (muOS's Pickles): N frames with L2 held leave the game where 4N without it do, and only N
 * pictures and N frames of sound come out.   ff_own <core.so> <game> [N]      (PTL_STOCK_DIR for the link cores) */
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "libretro.h"
static int hold; static unsigned pics; static size_t sound;
static void log_cb(enum retro_log_level l, const char *f, ...) { (void)l; (void)f; }
static bool env(unsigned c, void *d)
{
	switch (c) {
	case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY: case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY: *(const char **)d = "/tmp"; return true;
	case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: return true;
	case RETRO_ENVIRONMENT_GET_LOG_INTERFACE: ((struct retro_log_callback *)d)->log = log_cb; return true;
	case RETRO_ENVIRONMENT_GET_CAN_DUPE: *(bool *)d = true; return true;
	}
	return false;
}
static void video(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; pics++; }
static void audio(int16_t l, int16_t r) { (void)l; (void)r; sound++; }
static size_t batch(const int16_t *d, size_t n) { (void)d; sound += n; return n; }
static void poll(void) {}
static int16_t input(unsigned p, unsigned d, unsigned i, unsigned id) { (void)i; return hold && !p && d == RETRO_DEVICE_JOYPAD && id == RETRO_DEVICE_ID_JOYPAD_L2; }
int main(int c, char **v)
{
	void *h = dlopen(v[1], RTLD_NOW); int n = c > 3 ? atoi(v[3]) : 100, k, bad = 0;
	if (!h) { puts(dlerror()); return 2; }
#define F(n) __typeof__(&n) n##_ = (__typeof__(&n))dlsym(h, #n)
	F(retro_set_environment); F(retro_set_video_refresh); F(retro_set_audio_sample); F(retro_set_audio_sample_batch); F(retro_set_input_poll);
	F(retro_set_input_state); F(retro_init); F(retro_load_game); F(retro_run); F(retro_get_memory_data); F(retro_get_memory_size); F(retro_reset);
	retro_set_environment_(env); retro_set_video_refresh_(video); retro_set_audio_sample_(audio); retro_set_audio_sample_batch_(batch);
	retro_set_input_poll_(poll); retro_set_input_state_(input); retro_init_();
	FILE *f = fopen(v[2], "rb"); if (!f) return 2;
	fseek(f, 0, SEEK_END); long sz = ftell(f); rewind(f); void *b = malloc(sz); if (fread(b, 1, sz, f) != (size_t)sz) return 2;
	struct retro_game_info g = { v[2], b, (size_t)sz, NULL };
	unsigned char *ram[2]; size_t rn = 0; unsigned p[2]; size_t s[2];
	hold = getenv("FF_HOLD") != NULL; (void)retro_reset_;
	if (!retro_load_game_(&g)) { puts("load failed"); return 2; }
	pics = 0; sound = 0;
	for (k = 0; k < (hold ? n : 4 * n); k++) retro_run_();
	rn = retro_get_memory_size_(RETRO_MEMORY_SYSTEM_RAM); ram[0] = retro_get_memory_data_(RETRO_MEMORY_SYSTEM_RAM);
	unsigned long long x = 1469598103934665603ull; for (size_t i = 0; ram[0] && i < rn; i++) x = (x ^ ram[0][i]) * 1099511628211ull;
	(void)ram[1]; (void)p; (void)s; (void)bad;
	printf("ram %zu %016llx runs %d pictures %u sound %zu\n", rn, x, k, pics, sound);
	return 0;
}
