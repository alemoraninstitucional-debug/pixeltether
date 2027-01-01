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

int pt_fe_start(struct pt_fe *f);        /* run thread paced by audio (or monotonic clock if no audio) */
void pt_fe_stop(struct pt_fe *f);
void pt_fe_prepare_loop(struct pt_fe *f); /* reset stop flag before spawning a caller-owned thread for pt_fe_run_loop */
void pt_fe_run_loop(struct pt_fe *f);    /* run the paced loop on the caller's thread until pt_fe_stop() */
int pt_fe_run_frame(struct pt_fe *f);    /* one frame, synchronous (headless / tests); 0 = ok */
void pt_fe_set_input(struct pt_fe *f, uint32_t pad);   /* libretro joypad bits B Y Sel Start U D L R A X L R */
/* bind an external atomic pad word sampled right before each retro_run (lock-free UI input); NULL = internal */
void pt_fe_bind_input(struct pt_fe *f, const uint32_t *atomic_pad);
/* the same for the two analog sticks (N64): left x | left y << 16 | right x << 32 | right y << 48, each int16, down / right positive */
void pt_fe_bind_sticks(struct pt_fe *f, const uint64_t *atomic_sticks);
/* optional callback invoked immediately when a new video frame is published to the triple buffer */
void pt_fe_set_frame_cb(struct pt_fe *f, void (*cb)(void *ctx), void *ctx);

/* newest frame not yet returned, copied tightly packed into dst: fmt 0 = RGB565, 1 = RGBA bytes (from XRGB8888).
 * Returns 1 and fills the out values, 0 = nothing new, -1 = dst is too small for it (w, h, fmt say what it takes). aspect1000 = display aspect * 1000. */
int pt_fe_frame(struct pt_fe *f, void *dst, size_t cap, unsigned *w, unsigned *h, int *fmt, unsigned *aspect1000);
/* stereo frames copied into dst (interleaved int16); non-blocking */
size_t pt_fe_audio_read(struct pt_fe *f, int16_t *dst, size_t frames);
/* wait up to timeout_ms for stereo frames and copy into dst; wakes the emu thread when space frees up */
size_t pt_fe_audio_read_wait(struct pt_fe *f, int16_t *dst, size_t frames, int timeout_ms);
void pt_fe_audio_wake(struct pt_fe *f);
/* optional resampled output rate (Hz, 0 = core rate) and target/cap queue latency (ms, 0 = defaults 12/36 ms) */
void pt_fe_set_audio_output_rate(struct pt_fe *f, unsigned out_rate);
void pt_fe_set_audio_latency(struct pt_fe *f, unsigned high_water_ms, unsigned max_ms);
/* report external audio device queued/buffer frames (at output rate) so DRC regulates total latency */
void pt_fe_report_audio_device(struct pt_fe *f, unsigned queued_frames, unsigned buf_frames);
unsigned pt_fe_audio_rate(struct pt_fe *f);
double pt_fe_audio_queued_ms(struct pt_fe *f);
double pt_fe_audio_drc_ratio(struct pt_fe *f);
double pt_fe_fps(struct pt_fe *f);
double pt_fe_measured_fps(struct pt_fe *f);
uint64_t pt_fe_frames(struct pt_fe *f);
const char *pt_fe_core_name(struct pt_fe *f);

int pt_fe_save_sram(struct pt_fe *f);                /* 0 = ok, 1 = the game has no battery RAM, <0 error */
int pt_fe_save_state(struct pt_fe *f, int slot);
int pt_fe_load_state(struct pt_fe *f, int slot);
int pt_fe_has_state(struct pt_fe *f, int slot);

/* JSON [{"key","desc","values":[..],"cur","def"}] of the core options (malloc, free it) */
char *pt_fe_options_json(struct pt_fe *f);
int pt_fe_set_option(struct pt_fe *f, const char *key, const char *val);   /* 0 = ok, persisted */
/* next queued OSD message (RETRO_ENVIRONMENT_SET_MESSAGE); 1 = copied into out, 0 = none */
int pt_fe_next_message(struct pt_fe *f, char *out, size_t cap);

#endif
