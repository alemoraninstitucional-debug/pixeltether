/* pt_host backend for libretro cores (generic: not tied to gpSP).
 * Each instance is a separate copy of the core library (each slot may use another build of the core):
 *   glibc:   dlmopen(LM_ID_NEWLM, core)          (one namespace per instance)
 *   Android: dlopen(<core>) of a per-slot copy    (bionic has no dlmopen: the host copies the verified
 *            library to <cache>/cores/<build>/p<idx>.so, so every slot owns its globals)
 * Video: software framebuffers (RGB565 / XRGB8888 / 0RGB1555, converted to RGB565). Hardware-rendered cores
 * (SET_HW_RENDER) are refused for now; the EGL offscreen path is planned for the shared-screen kind.
 * Linked instances: the optional PixelTether extension retro_pt_link_attach / retro_pt_link_detach. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "libretro.h"
#include "pth_libretro.h"

#define MAXI 8   /* slots 0-3; 4-7 for tests that run replay copies next to the host copies */

struct lr_inst {
  struct pth_lr *lr;
  unsigned idx;
  void *h;
  void (*run)(void);
  bool (*load_game)(const struct retro_game_info *);
  size_t (*ser_size)(void);
  bool (*ser)(void *, size_t);
  bool (*unser)(const void *, size_t);
  void *(*mem_data)(unsigned);
  size_t (*mem_size)(unsigned);
  void (*reset)(void);
  void (*unload)(void);
  void (*deinit)(void);
  void (*attach)(void *, unsigned);
  void (*detach)(void);
  enum retro_pixel_format fmt;
  const void *frame;
  unsigned fw, fh;
  size_t fpitch;
  int have_frame;
  uint16_t *conv;
  size_t conv_cap;
  int16_t *audio;
  size_t audio_n, audio_cap;
  uint32_t buttons[4];
  unsigned rate;
  void *content;
  int hw_refused;
  char build[96];
};

struct pth_lr {
  int use_dlopen;                  /* 1: plain dlopen of a per-slot copy (Android) */
  char sysdir[1024];
  const char *(*opt)(void *ctx, const char *key);
  void *opt_ctx;
  void (*log)(void *ctx, const char *line);
  void *log_ctx;
  char name[64];
  struct lr_inst *inst[MAXI];
  struct pth_backend be;
};

static struct lr_inst *cur[MAXI];

static void lr_logf(struct lr_inst *in, const char *fmt, ...)
{
  char b[512];
  va_list ap;
  va_start(ap, fmt);
  int k = snprintf(b, sizeof(b), "core[%u]: ", in ? in->idx : 0);
  vsnprintf(b + k, sizeof(b) - (size_t)k, fmt, ap);
  va_end(ap);
  size_t n = strlen(b);
  while (n && (b[n - 1] == '\n' || b[n - 1] == '\r')) b[--n] = 0;
  if (in && in->lr->log) in->lr->log(in->lr->log_ctx, b);
}

#define T(i)                                                                                             \
  static void lrlog##i(enum retro_log_level l, const char *fmt, ...)                                         \
  { char b[480]; va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof(b), fmt, ap); va_end(ap);            \
    if (l >= RETRO_LOG_WARN) lr_logf(cur[i], "%s", b); }                                                  \
  static bool env##i(unsigned cmd, void *data) { return env_common(cur[i], cmd, data); }                   \
  static void video##i(const void *d, unsigned w, unsigned h, size_t p)                                    \
  { struct lr_inst *in = cur[i]; if (d) { in->frame = d; in->fw = w; in->fh = h; in->fpitch = p; in->have_frame = 1; } } \
  static void sample##i(int16_t l, int16_t r) { int16_t s[2] = { l, r }; audio_add(cur[i], s, 1); }      \
  static size_t batch##i(const int16_t *d, size_t f) { audio_add(cur[i], d, f); return f; }              \
  static int16_t input##i(unsigned port, unsigned dev, unsigned idx, unsigned id)                         \
  { return input_common(cur[i], port, dev, idx, id); }

static void audio_add(struct lr_inst *in, const int16_t *d, size_t f)
{
  if (in->audio_n + f > in->audio_cap) {
    size_t cap = (in->audio_n + f) * 2;
    int16_t *p = realloc(in->audio, cap * 4);
    if (!p) return;
    in->audio = p; in->audio_cap = cap;
  }
  memcpy(in->audio + in->audio_n * 2, d, f * 4);
  in->audio_n += f;
}

static int16_t input_common(struct lr_inst *in, unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  (void)idx;
  if (port >= 4 || (dev & RETRO_DEVICE_MASK) != RETRO_DEVICE_JOYPAD) return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)(in->buttons[port] & 0xFFFF);
  return id < 16 ? (int16_t)((in->buttons[port] >> id) & 1) : 0;
}

static bool env_common(struct lr_inst *in, unsigned cmd, void *data);
T(0) T(1) T(2) T(3) T(4) T(5) T(6) T(7)
static void (*const logs[MAXI])(enum retro_log_level, const char *, ...) = { lrlog0, lrlog1, lrlog2, lrlog3, lrlog4, lrlog5, lrlog6, lrlog7 };
static bool (*const envs[MAXI])(unsigned, void *) = { env0, env1, env2, env3, env4, env5, env6, env7 };
static void (*const videos[MAXI])(const void *, unsigned, unsigned, size_t) = { video0, video1, video2, video3, video4, video5, video6, video7 };
static void (*const samples[MAXI])(int16_t, int16_t) = { sample0, sample1, sample2, sample3, sample4, sample5, sample6, sample7 };
static size_t (*const batches[MAXI])(const int16_t *, size_t) = { batch0, batch1, batch2, batch3, batch4, batch5, batch6, batch7 };
static int16_t (*const inputs[MAXI])(unsigned, unsigned, unsigned, unsigned) = { input0, input1, input2, input3, input4, input5, input6, input7 };
static void poll_cb(void) {}

static bool env_common(struct lr_inst *in, unsigned cmd, void *data)
{
  struct pth_lr *lr = in->lr;
  switch (cmd & 0xFFFF) {
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    *(const char **)data = lr->sysdir;
    return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = data;
    v->value = lr->opt ? lr->opt(lr->opt_ctx, v->key) : NULL;
    return v->value != NULL;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    *(bool *)data = false;
    return true;
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: {
    enum retro_pixel_format f = *(const enum retro_pixel_format *)data;
    if (f != RETRO_PIXEL_FORMAT_RGB565 && f != RETRO_PIXEL_FORMAT_XRGB8888 && f != RETRO_PIXEL_FORMAT_0RGB1555)
      return false;
    in->fmt = f;
    return true;
  }
  case RETRO_ENVIRONMENT_GET_CAN_DUPE:
    *(bool *)data = true;
    return true;
  case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
    ((struct retro_log_callback *)data)->log = logs[in->idx];
    return true;
  case RETRO_ENVIRONMENT_SET_HW_RENDER:
    in->hw_refused = 1;                         /* EGL offscreen rendering: planned for shared-screen */
    return false;
  default:
    return false;
  }
}

static void *sym(struct lr_inst *in, const char *n, int required, char *err, size_t el)
{
  void *p = dlsym(in->h, n);
  if (!p && required) snprintf(err, el, "core lacks %s", n);
  return p;
}

static void *lr_open(void *ctx, unsigned idx, const char *core, char *err, size_t errlen)
{
  struct pth_lr *lr = ctx;
  if (idx >= MAXI) { snprintf(err, errlen, "slot %u", idx); return NULL; }
  struct lr_inst *in = calloc(1, sizeof(*in));
  if (!in) return NULL;
  in->lr = lr; in->idx = idx; in->fmt = RETRO_PIXEL_FORMAT_0RGB1555;
  cur[idx] = in;
  if (lr->use_dlopen) {
    in->h = dlopen(core, RTLD_NOW | RTLD_LOCAL);
  } else {
#if defined(__GLIBC__)
    in->h = dlmopen(LM_ID_NEWLM, core, RTLD_NOW | RTLD_LOCAL);
#else
    in->h = dlopen(core, RTLD_NOW | RTLD_LOCAL);
#endif
  }
  if (!in->h) { snprintf(err, errlen, "load core: %s", dlerror()); free(in); cur[idx] = NULL; return NULL; }
  void (*set_env)(retro_environment_t) = sym(in, "retro_set_environment", 1, err, errlen);
  void (*set_video)(retro_video_refresh_t) = sym(in, "retro_set_video_refresh", 1, err, errlen);
  void (*set_sample)(retro_audio_sample_t) = sym(in, "retro_set_audio_sample", 1, err, errlen);
  void (*set_batch)(retro_audio_sample_batch_t) = sym(in, "retro_set_audio_sample_batch", 1, err, errlen);
  void (*set_poll)(retro_input_poll_t) = sym(in, "retro_set_input_poll", 1, err, errlen);
  void (*set_input)(retro_input_state_t) = sym(in, "retro_set_input_state", 1, err, errlen);
  void (*init)(void) = sym(in, "retro_init", 1, err, errlen);
  void (*sysinfo)(struct retro_system_info *) = sym(in, "retro_get_system_info", 1, err, errlen);
  in->run = sym(in, "retro_run", 1, err, errlen);
  in->load_game = sym(in, "retro_load_game", 1, err, errlen);
  in->ser_size = sym(in, "retro_serialize_size", 1, err, errlen);
  in->ser = sym(in, "retro_serialize", 1, err, errlen);
  in->unser = sym(in, "retro_unserialize", 1, err, errlen);
  in->mem_data = sym(in, "retro_get_memory_data", 1, err, errlen);
  in->mem_size = sym(in, "retro_get_memory_size", 1, err, errlen);
  in->reset = sym(in, "retro_reset", 1, err, errlen);
  in->unload = sym(in, "retro_unload_game", 0, err, errlen);
  in->deinit = sym(in, "retro_deinit", 0, err, errlen);
  in->attach = sym(in, "retro_pt_link_attach", 0, err, errlen);
  in->detach = sym(in, "retro_pt_link_detach", 0, err, errlen);
  if (!set_env || !set_video || !set_sample || !set_batch || !set_poll || !set_input || !init || !sysinfo ||
      !in->run || !in->load_game || !in->ser_size || !in->ser || !in->unser || !in->mem_data || !in->mem_size ||
      !in->reset) {
    dlclose(in->h); free(in); cur[idx] = NULL; return NULL;
  }
  struct retro_system_info si;
  memset(&si, 0, sizeof(si));
  sysinfo(&si);
  {
    const char *(*bid)(void) = sym(in, "retro_pt_build_id", 0, err, errlen);
    if (bid && bid())
      snprintf(in->build, sizeof(in->build), "%s", bid());
    else
      snprintf(in->build, sizeof(in->build), "%s %s", si.library_name ? si.library_name : "?",
               si.library_version ? si.library_version : "?");
  }
  set_env(envs[idx]);
  set_video(videos[idx]);
  set_sample(samples[idx]);
  set_batch(batches[idx]);
  set_poll(poll_cb);
  set_input(inputs[idx]);
  init();
  lr->inst[idx] = in;
  return in;
}

static int lr_load(void *p, const char *path)
{
  struct lr_inst *in = p;
  FILE *f = fopen(path, "rb");
  if (!f) return -1;
  fseek(f, 0, SEEK_END);
  long n = ftell(f);
  fseek(f, 0, SEEK_SET);
  if (n <= 0 || n > (64L << 20)) { fclose(f); return -1; }
  in->content = malloc((size_t)n);
  if (!in->content || fread(in->content, 1, (size_t)n, f) != (size_t)n) { fclose(f); return -1; }
  fclose(f);
  struct retro_game_info gi = { path, in->content, (size_t)n, NULL };
  cur[in->idx] = in;
  if (!in->load_game(&gi)) return -1;
  if (in->hw_refused) { lr_logf(in, "hardware-rendered cores are not supported yet"); return -1; }
  in->rate = 0;
  return 0;
}

static size_t lr_state_size(void *p) { return ((struct lr_inst *)p)->ser_size(); }
static int lr_save(void *p, void *b, size_t n) { return ((struct lr_inst *)p)->ser(b, n) ? 0 : -1; }
static int lr_loadst(void *p, const void *b, size_t n) { return ((struct lr_inst *)p)->unser(b, n) ? 0 : -1; }
static void *lr_mem(void *p, size_t *n)
{
  struct lr_inst *in = p;
  *n = in->mem_size(RETRO_MEMORY_SAVE_RAM);
  return *n ? in->mem_data(RETRO_MEMORY_SAVE_RAM) : NULL;
}
static void lr_reset(void *p) { ((struct lr_inst *)p)->reset(); }
static void lr_set_input(void *p, unsigned port, uint32_t b) { if (port < 4) ((struct lr_inst *)p)->buttons[port] = b; }
static void lr_run(void *p)
{
  struct lr_inst *in = p;
  in->have_frame = 0;
  in->audio_n = 0;
  in->run();
}

static int lr_video(void *p, const uint16_t **px, unsigned *w, unsigned *h, size_t *pitch_px)
{
  struct lr_inst *in = p;
  if (!in->have_frame) return 0;
  *w = in->fw; *h = in->fh;
  if (in->fmt == RETRO_PIXEL_FORMAT_RGB565) {
    *px = in->frame;
    *pitch_px = in->fpitch / 2;
    return 1;
  }
  size_t need = (size_t)in->fw * in->fh;
  if (need > in->conv_cap) {
    uint16_t *c = realloc(in->conv, need * 2);
    if (!c) return 0;
    in->conv = c; in->conv_cap = need;
  }
  for (unsigned y = 0; y < in->fh; y++) {
    uint16_t *o = in->conv + (size_t)y * in->fw;
    if (in->fmt == RETRO_PIXEL_FORMAT_XRGB8888) {
      const uint32_t *s = (const uint32_t *)((const uint8_t *)in->frame + y * in->fpitch);
      for (unsigned x = 0; x < in->fw; x++)
        o[x] = (uint16_t)((s[x] >> 8 & 0xF800) | (s[x] >> 5 & 0x07E0) | (s[x] >> 3 & 0x001F));
    } else {
      const uint16_t *s = (const uint16_t *)((const uint8_t *)in->frame + y * in->fpitch);
      for (unsigned x = 0; x < in->fw; x++)
        o[x] = (uint16_t)((s[x] << 1 & 0xFFC0) | (s[x] >> 4 & 0x20) | (s[x] & 0x1F));
    }
  }
  *px = in->conv;
  *pitch_px = in->fw;
  return 1;
}

static size_t lr_audio(void *p, const int16_t **st, unsigned *rate)
{
  struct lr_inst *in = p;
  *st = in->audio;
  *rate = in->lr->opt ? 0 : 0;
  return in->audio_n;
}

static int lr_attach(void *p, struct pt_link_port *port, unsigned side)
{
  struct lr_inst *in = p;
  if (!in->attach) return -1;
  in->attach(port, side);
  return 0;
}
static void lr_detach(void *p) { struct lr_inst *in = p; if (in->detach) in->detach(); }

static void lr_close(void *p)
{
  struct lr_inst *in = p;
  if (!in) return;
  if (in->unload) in->unload();
  if (in->deinit) in->deinit();
  /* the library copy stays mapped: some cores do not survive dlclose + reload in one process */
  in->lr->inst[in->idx] = NULL;
  free(in->conv); free(in->audio); free(in->content);
  free(in);
}

static const char *lr_build(void *p) { return ((struct lr_inst *)p)->build; }
static void *lr_ext(void *p, const char *n) { return dlsym(((struct lr_inst *)p)->h, n); }
static const char *lr_name(void *ctx) { return ((struct pth_lr *)ctx)->name; }

struct pth_lr *pth_lr_new(const struct pth_lr_cfg *c)
{
  struct pth_lr *lr = calloc(1, sizeof(*lr));
  if (!lr) return NULL;
  lr->use_dlopen = c->per_slot_copies;
  snprintf(lr->sysdir, sizeof(lr->sysdir), "%s", c->system_dir ? c->system_dir : ".");
  snprintf(lr->name, sizeof(lr->name), "%s", c->core_name ? c->core_name : "core");
  lr->opt = c->option; lr->opt_ctx = c->ctx;
  lr->log = c->log; lr->log_ctx = c->ctx;
  struct pth_backend *b = &lr->be;
  b->ctx = lr;
  b->open = lr_open; b->load = lr_load; b->state_size = lr_state_size; b->save_state = lr_save;
  b->load_state = lr_loadst; b->save_mem = lr_mem; b->reset = lr_reset; b->set_input = lr_set_input;
  b->run = lr_run; b->video = lr_video; b->audio = lr_audio; b->link_attach = lr_attach;
  b->link_detach = lr_detach; b->close = lr_close; b->core_build = lr_build; b->core_name = lr_name;
  b->ext = lr_ext;
  return lr;
}

const struct pth_backend *pth_lr_backend(struct pth_lr *lr) { return &lr->be; }
void pth_lr_free(struct pth_lr *lr) { free(lr); }
