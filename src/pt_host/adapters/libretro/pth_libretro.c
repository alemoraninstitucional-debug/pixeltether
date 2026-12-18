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

#define MAXI 8    /* slots 0-3; 4-7 for tests that run replay copies next to the host copies */
#define MAXV 160  /* core options kept per instance */
#define MAXOV 64  /* overrides set through pth_backend.set_option */

struct lr_var { char key[48]; char desc[96]; char values[512]; char def[48]; };
struct lr_ov { char key[48]; char val[48]; };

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
  void (*av_info)(struct retro_system_av_info *);
  const char *(*twin_opt)(const char *);
  struct lr_var *var;              /* options announced by the core (SET_VARIABLES / SET_CORE_OPTIONS*) */
  unsigned nvar;
  struct lr_ov ov[MAXOV];          /* values set by the host: served back through GET_VARIABLE */
  unsigned nov;
  int var_dirty;                   /* GET_VARIABLE_UPDATE answers true once after a set */
  void *content;
  int loaded;
  int hw_refused;
  int skip_video, skip_audio;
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
  { struct lr_inst *in = cur[i]; if (d && !in->skip_video) { in->frame = d; in->fw = w; in->fh = h; in->fpitch = p; in->have_frame = 1; } } \
  static void sample##i(int16_t l, int16_t r) { if (!cur[i]->skip_audio) { int16_t s[2] = { l, r }; audio_add(cur[i], s, 1); } } \
  static size_t batch##i(const int16_t *d, size_t f) { if (!cur[i]->skip_audio) audio_add(cur[i], d, f); return f; }              \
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

/* ---- core options -------------------------------------------------------------------------------------- */
static struct lr_var *var_new(struct lr_inst *in, const char *key)
{
  if (!in->var) {
    in->var = calloc(MAXV, sizeof(*in->var));
    if (!in->var) return NULL;
  }
  if (in->nvar >= MAXV) return NULL;
  struct lr_var *v = &in->var[in->nvar++];
  memset(v, 0, sizeof(*v));
  snprintf(v->key, sizeof(v->key), "%s", key);
  return v;
}

static void var_val(struct lr_var *v, const char *val)
{
  size_t n = strlen(v->values);
  if (n + strlen(val) + 2 >= sizeof(v->values)) return;
  if (n) v->values[n++] = '|';
  strcpy(v->values + n, val);
}

static void var_def(struct lr_var *v, const char *def)
{
  if (def && *def) { snprintf(v->def, sizeof(v->def), "%s", def); return; }
  snprintf(v->def, sizeof(v->def), "%s", v->values);
  char *bar = strchr(v->def, '|');
  if (bar) *bar = 0;
}

static void copy_utf8(char *dst, size_t cap, const char *src)
{
  if (!cap) return;
  if (!src) { dst[0] = 0; return; }
  size_t n = strlen(src);
  if (n >= cap) {
    n = cap - 1;
    while (n > 0 && (((unsigned char)src[n]) & 0xC0) == 0x80) n--;
  }
  memcpy(dst, src, n);
  dst[n] = 0;
}

static void vars_reset(struct lr_inst *in) { free(in->var); in->var = NULL; in->nvar = 0; }

static void vars_from_variables(struct lr_inst *in, const struct retro_variable *vs)
{
  if (!vs || !vs->key) return;
  vars_reset(in);
  for (; vs->key; vs++) {
    struct lr_var *v = var_new(in, vs->key);
    if (!v) break;
    const char *val = vs->value ? vs->value : "";
    const char *semi = strstr(val, "; ");
    if (semi) {
      size_t n = (size_t)(semi - val);
      char tmp[128];
      if (n >= sizeof(tmp)) n = sizeof(tmp) - 1;
      memcpy(tmp, val, n);
      tmp[n] = 0;
      copy_utf8(v->desc, sizeof(v->desc), tmp);
      val = semi + 2;
    } else {
      copy_utf8(v->desc, sizeof(v->desc), vs->key);
    }
    snprintf(v->values, sizeof(v->values), "%s", val);     /* "a|b|c": the first one is the default */
    var_def(v, NULL);
  }
}

static void vars_from_defs(struct lr_inst *in, const struct retro_core_option_definition *d,
                           const struct retro_core_option_definition *local)
{
  if (!d) d = local;
  if (!d || !d->key) return;
  vars_reset(in);
  for (; d->key; d++) {
    struct lr_var *v = var_new(in, d->key);
    if (!v) break;
    const char *desc = d->desc;
    if (local && local != d) {
      for (const struct retro_core_option_definition *ld = local; ld->key; ld++)
        if (!strcmp(ld->key, d->key) && ld->desc && *ld->desc) { desc = ld->desc; break; }
    }
    copy_utf8(v->desc, sizeof(v->desc), (desc && *desc) ? desc : d->key);
    for (int i = 0; i < RETRO_NUM_CORE_OPTION_VALUES_MAX && d->values[i].value; i++) var_val(v, d->values[i].value);
    var_def(v, d->default_value);
  }
}

static void vars_from_defs_v2(struct lr_inst *in, const struct retro_core_option_v2_definition *d,
                              const struct retro_core_option_v2_definition *local)
{
  if (!d) d = local;
  if (!d || !d->key) return;
  vars_reset(in);
  for (; d->key; d++) {
    struct lr_var *v = var_new(in, d->key);
    if (!v) break;
    const char *desc = (d->desc && *d->desc) ? d->desc : d->desc_categorized;
    if (local && local != d) {
      for (const struct retro_core_option_v2_definition *ld = local; ld->key; ld++)
        if (!strcmp(ld->key, d->key)) {
          if (ld->desc && *ld->desc) desc = ld->desc;
          else if (ld->desc_categorized && *ld->desc_categorized) desc = ld->desc_categorized;
          break;
        }
    }
    copy_utf8(v->desc, sizeof(v->desc), (desc && *desc) ? desc : d->key);
    for (int i = 0; i < RETRO_NUM_CORE_OPTION_VALUES_MAX && d->values[i].value; i++) var_val(v, d->values[i].value);
    var_def(v, d->default_value);
  }
}

/* Lock rule for core options of the host's local instance (default-deny): an option that can change what the
 * emulation computes, how fast it runs or how the link behaves must not change while a game runs. Locked when
 * the key contains one of LOCK_HINTS (gpSP: gpsp_serial, gpsp_link_*, gpsp_frameskip*, gpsp_bios,
 * gpsp_boot_mode, gpsp_drc, gpsp_sprlim, gpsp_rtc*, gpsp_rumble, gpsp_sound_rate, gpsp_turbo_period).
 * Free only when the key is a presentation option matching FREE_HINTS (gpSP: gpsp_color_correction,
 * gpsp_frame_mixing). Any key matching neither list is locked. */
static const char *const LOCK_HINTS[] = {
  "serial", "link", "frameskip", "skip", "overclock", "clock", "cpu", "cycle", "bios", "boot", "drc", "dynarec",
  "jit", "rtc", "rumble", "sound_rate", "rate", "sprlim", "sprite", "turbo", "region", "timing", "sync", "save",
  "memory", "hack", "speed", NULL };
static const char *const FREE_HINTS[] = {
  "color", "colour", "filter", "palette", "shader", "mixing", "border", "overlay", "aspect", "scal", "gamma",
  "brightness", NULL };

int pth_lr_option_locked(const char *key)
{
  for (int i = 0; LOCK_HINTS[i]; i++) if (strstr(key, LOCK_HINTS[i])) return 1;
  for (int i = 0; FREE_HINTS[i]; i++) if (strstr(key, FREE_HINTS[i])) return 0;
  return 1;
}

static const char *ov_find(const struct lr_inst *in, const char *key)
{
  for (unsigned i = 0; i < in->nov; i++) if (!strcmp(in->ov[i].key, key)) return in->ov[i].val;
  return NULL;
}

static int value_ok(const char *values, const char *val)
{
  size_t n = strlen(val);
  if (!n) return 0;
  for (const char *p = values; *p;) {
    const char *e = strchr(p, '|');
    size_t k = e ? (size_t)(e - p) : strlen(p);
    if (k == n && !memcmp(p, val, n)) return 1;
    if (!e) break;
    p = e + 1;
  }
  return 0;
}

static int lr_set_option(void *p, const char *key, const char *val)
{
  struct lr_inst *in = p;
  if (!in || !key || !val) return -1;
  const struct lr_var *v = NULL;
  for (unsigned i = 0; i < in->nvar; i++) if (!strcmp(in->var[i].key, key)) v = &in->var[i];
  if (!v || !value_ok(v->values, val) || strlen(val) >= sizeof(in->ov[0].val)) return -1;
  unsigned i;
  for (i = 0; i < in->nov; i++) if (!strcmp(in->ov[i].key, key)) break;
  if (i == in->nov) {
    if (in->nov >= MAXOV) return -1;
    in->nov++;
    snprintf(in->ov[i].key, sizeof(in->ov[i].key), "%s", key);
  }
  snprintf(in->ov[i].val, sizeof(in->ov[i].val), "%s", val);
  in->var_dirty = 1;
  return 0;
}

static int lr_options(void *p, struct pth_option *out, int max)
{
  struct lr_inst *in = p;
  int n = 0;
  for (unsigned i = 0; i < in->nvar && n < max; i++) {
    const struct lr_var *v = &in->var[i];
    struct pth_option *o = &out[n++];
    memset(o, 0, sizeof(*o));
    snprintf(o->key, sizeof(o->key), "%s", v->key);
    snprintf(o->desc, sizeof(o->desc), "%s", v->desc);
    snprintf(o->values, sizeof(o->values), "%s", v->values);
    snprintf(o->def, sizeof(o->def), "%s", v->def);
    const char *cur = ov_find(in, v->key);
    if (!cur && in->lr->opt) cur = in->lr->opt(in->lr->opt_ctx, v->key);
    if (!cur && in->loaded && in->twin_opt) cur = in->twin_opt(v->key);
    snprintf(o->cur, sizeof(o->cur), "%s", cur ? cur : v->def);
    o->locked = pth_lr_option_locked(v->key);
  }
  return n;
}

static bool env_common(struct lr_inst *in, unsigned cmd, void *data)
{
  struct pth_lr *lr = in->lr;
  switch (cmd & 0xFFFF) {
  case RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
    if (data) *(unsigned *)data = 2;
    return true;
  case RETRO_ENVIRONMENT_SET_VARIABLES:
    if (data) vars_from_variables(in, data);
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
    if (data) vars_from_defs(in, data, NULL);
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL: {
    const struct retro_core_options_intl *o = data;
    if (o) vars_from_defs(in, o->us, o->local);
    return true;
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2: {
    const struct retro_core_options_v2 *o = data;
    if (o && o->definitions) vars_from_defs_v2(in, o->definitions, NULL);
    return true;
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL: {
    const struct retro_core_options_v2_intl *o = data;
    if (o) vars_from_defs_v2(in, o->us ? o->us->definitions : NULL, o->local ? o->local->definitions : NULL);
    return true;
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK:
    return true;
  case RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO: {
    const struct retro_system_av_info *av = data;
    if (av && av->timing.sample_rate > 0) in->rate = (unsigned)(av->timing.sample_rate + 0.5);
    return true;
  }
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    *(const char **)data = lr->sysdir;
    return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = data;
    v->value = ov_find(in, v->key);
    if (!v->value) v->value = lr->opt ? lr->opt(lr->opt_ctx, v->key) : NULL;
    return v->value != NULL;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    *(bool *)data = in->var_dirty != 0;
    in->var_dirty = 0;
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
  case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
    if (data) *(int *)data = (in->skip_video ? 0 : 1) | (in->skip_audio ? 0 : 2);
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
  in->av_info = sym(in, "retro_get_system_av_info", 0, err, errlen);
  in->twin_opt = sym(in, "retro_gpsp_twin_option", 0, err, errlen);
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
  in->loaded = 1;
  if (in->hw_refused) { lr_logf(in, "hardware-rendered cores are not supported yet"); return -1; }
  in->rate = 0;
  if (in->av_info) {
    struct retro_system_av_info av;
    memset(&av, 0, sizeof(av));
    in->av_info(&av);
    if (av.timing.sample_rate > 0) in->rate = (unsigned)(av.timing.sample_rate + 0.5);
  }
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
  *rate = in->rate;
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
  if (in->loaded && in->unload) in->unload();
  if (in->deinit) in->deinit();
  /* the library copy stays mapped: some cores do not survive dlclose + reload in one process */
  in->lr->inst[in->idx] = NULL;
  free(in->conv); free(in->audio); free(in->content); free(in->var);
  free(in);
}

static void lr_set_headless(void *p, int video_off, int audio_off)
{
  struct lr_inst *in = p;
  if (!in) return;
  in->skip_video = video_off ? 1 : 0;
  in->skip_audio = audio_off ? 1 : 0;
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
  b->options = lr_options; b->set_option = lr_set_option;
  b->set_headless = lr_set_headless;
  return lr;
}

const struct pth_backend *pth_lr_backend(struct pth_lr *lr) { return &lr->be; }
void pth_lr_free(struct pth_lr *lr) { free(lr); }
