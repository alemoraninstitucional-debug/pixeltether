/* two_games <core.so> <game> [frames]: the same game twice without closing the library, as the phone app and RetroArch do.
 * The frontend forgets the pixel format between games, so the core has to say it for each. Ends 0 if it does and both draw. */
#include <dlfcn.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "libretro.h"
static int fmt, pics;
static size_t pitch_min;
static const char *sysdir;
static void logs(enum retro_log_level l, const char *f, ...) { (void)l; (void)f; }
static bool env(unsigned c, void *d)
{
	switch (c) {
	case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: fmt = *(enum retro_pixel_format *)d; return true;
	case RETRO_ENVIRONMENT_GET_LOG_INTERFACE: ((struct retro_log_callback *)d)->log = logs; return true;
	case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY: case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY: *(const char **)d = sysdir; return true;
	case RETRO_ENVIRONMENT_GET_CAN_DUPE: *(bool *)d = true; return true;
	}
	return false;
}
static void video(const void *d, unsigned w, unsigned h, size_t p) { (void)h; if (d && d != RETRO_HW_FRAME_BUFFER_VALID && w) { pics++; if (!pitch_min || p / w < pitch_min) pitch_min = p / w; } }
static void snd(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t sndb(const int16_t *d, size_t n) { (void)d; return n; }
static void poll(void) { }
static int16_t in(unsigned a, unsigned b, unsigned c, unsigned d) { (void)a; (void)b; (void)c; (void)d; return 0; }
#define F(r, n, ...) r (*n)(__VA_ARGS__) = (r (*)(__VA_ARGS__))dlsym(h, #n)
int main(int c, char **v)
{
	void *h = dlopen(v[1], RTLD_NOW | RTLD_LOCAL);
	int k, i, n = c > 3 ? atoi(v[3]) : 200, bad = 0;
	FILE *f;
	struct retro_game_info g = { v[2], NULL, 0, NULL };
	if (!h) { puts(dlerror()); return 2; }
	sysdir = getenv("SYSDIR") ? getenv("SYSDIR") : ".";
	if (!(f = fopen(v[2], "rb"))) return 2;
	fseek(f, 0, SEEK_END); g.size = ftell(f); rewind(f);
	if (!getenv("PATH_ONLY")) { g.data = malloc(g.size); if (fread((void *)g.data, 1, g.size, f) != g.size) return 2; }
	fclose(f);
	F(void, retro_set_environment, retro_environment_t); F(void, retro_set_video_refresh, retro_video_refresh_t);
	F(void, retro_set_audio_sample, retro_audio_sample_t); F(void, retro_set_audio_sample_batch, retro_audio_sample_batch_t);
	F(void, retro_set_input_poll, retro_input_poll_t); F(void, retro_set_input_state, retro_input_state_t);
	F(void, retro_init, void); F(void, retro_deinit, void); F(bool, retro_load_game, const struct retro_game_info *);
	F(void, retro_unload_game, void); F(void, retro_run, void);
	for (k = 1; k <= 2; k++) {
		fmt = -1; pics = 0; pitch_min = 0;
		retro_set_environment(env); retro_set_video_refresh(video); retro_set_audio_sample(snd); retro_set_audio_sample_batch(sndb);
		retro_set_input_poll(poll); retro_set_input_state(in); retro_init();
		if (!retro_load_game(&g)) { printf("game %d: not loaded\n", k); return 1; }
		for (i = 0; i < n; i++) retro_run();
		retro_unload_game(); retro_deinit();
		i = fmt == RETRO_PIXEL_FORMAT_XRGB8888 && pics && pitch_min >= 4;
		printf("game %d: format %d (1 = XRGB8888), %d pictures, %d bytes a pixel: %s\n", k, fmt, pics, (int)pitch_min, i ? "ok" : "WRONG");
		bad |= !i;
	}
	printf("two games %s\n", bad ? "FAIL" : "PASS");
	fflush(stdout); _Exit(bad);
}
