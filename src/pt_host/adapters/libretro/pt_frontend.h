/* Small generic libretro frontend (offline play on the phone, "Play" screen of PixelTether Room).
 * One core at a time: dlopen the core, environment callbacks (system/save dirs, core options, pixel format, input
 * descriptors, log), a run thread paced at the core's fps (or pt_fe_run_frame for headless tests), and hand-off
 * of video (newest frame), audio (ring of stereo int16) and input (one pad bitmask) to the UI thread(s).
 * No JNI here: cpp/frontend_jni.c wraps it, tests/pt_fe_test.c drives it headless on a PC. */
#ifndef PT_FRONTEND_H
#define PT_FRONTEND_H
#include <stddef.h>
#include <stdint.h>

struct pt_fe;

struct pt_fe_cfg {
  const char *core_path;       /* full path of the libretro core (the app only passes cores it ships) */
  const char *rom_path;        /* full path of the game */
  const char *system_dir;      /* BIOS dir (also core assets) */
  const char *save_dir;        /* SRAM <key>.srm, states <key>.st<slot>, options <core>.opts, core save dir */
  const char *key;             /* file base name of this game's saves */
  int language;                /* libretro language id: 0 English, 3 Spanish */
  const char *initial_opts;    /* "key=value\n..." applied when the user has not set the key (optional) */
  void (*log)(const char *line);
};

/* NULL + err on failure */
struct pt_fe *pt_fe_open(const struct pt_fe_cfg *c, char *err, size_t errlen);
/* stops the thread, writes the SRAM, unloads the core */
void pt_fe_close(struct pt_fe *f);

int pt_fe_start(struct pt_fe *f);        /* run thread paced at the core's frame rate */
void pt_fe_stop(struct pt_fe *f);
int pt_fe_run_frame(struct pt_fe *f);    /* one frame, synchronous (headless / tests); 0 = ok */
void pt_fe_set_input(struct pt_fe *f, uint32_t pad);   /* libretro joypad bits B Y Sel Start U D L R A X L R */

/* newest frame not yet returned, copied tightly packed into dst: fmt 0 = RGB565, 1 = RGBA bytes (from XRGB8888).
 * Returns 1 and fills the out values, 0 = nothing new / dst too small. aspect1000 = display aspect * 1000. */
int pt_fe_frame(struct pt_fe *f, void *dst, size_t cap, unsigned *w, unsigned *h, int *fmt, unsigned *aspect1000);
/* stereo frames copied into dst (interleaved int16) */
size_t pt_fe_audio_read(struct pt_fe *f, int16_t *dst, size_t frames);
unsigned pt_fe_audio_rate(struct pt_fe *f);
double pt_fe_fps(struct pt_fe *f);
uint64_t pt_fe_frames(struct pt_fe *f);
const char *pt_fe_core_name(struct pt_fe *f);

int pt_fe_save_sram(struct pt_fe *f);                /* 0 = ok, 1 = the game has no battery RAM, <0 error */
int pt_fe_save_state(struct pt_fe *f, int slot);
int pt_fe_load_state(struct pt_fe *f, int slot);
int pt_fe_has_state(struct pt_fe *f, int slot);

/* JSON [{"key","desc","values":[..],"cur","def"}] of the core options (malloc, free it) */
char *pt_fe_options_json(struct pt_fe *f);
int pt_fe_set_option(struct pt_fe *f, const char *key, const char *val);   /* 0 = ok, persisted */

#endif
