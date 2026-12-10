/* Generic libretro frontend for offline play (see pt_frontend.h). Single instance: libretro callbacks carry no
 * context, so one global points at the running frontend. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "libretro.h"
#include "pt_frontend.h"

#define MAXV 160
#define MAXOV 160
#define MAXFRAME_BYTES (1024u * 1024u * 4u)

struct var { char key[64], desc[96], values[512], def[64]; };
struct ov { char key[64], val[64]; };

struct pt_fe {
  void *h;
  void (*run)(void);
  bool (*load_game)(const struct retro_game_info *);
  size_t (*ser_size)(void);
  bool (*ser)(void *, size_t);
  bool (*unser)(const void *, size_t);
  void *(*mem_data)(unsigned);
  size_t (*mem_size)(unsigned);
  void (*unload)(void);
  void (*deinit)(void);
  char core_path[1024], sysdir[1024], savedir[1024], key[160], corename[64], lang_dummy;
  int language;
  void (*log)(const char *);
  enum retro_pixel_format fmt;
  int hw_refused, started;
  /* options */
  pthread_mutex_t omu;
  struct var var[MAXV]; unsigned nvar;
  struct ov ov[MAXOV]; unsigned nov;
  struct ov init[MAXOV]; unsigned ninit;
  int var_dirty;
  /* video */
  pthread_mutex_t vmu;
  uint8_t *vbuf; unsigned vw, vh; int vfmt; uint32_t vseq, vseen; unsigned aspect1000;
  /* audio */
  pthread_mutex_t amu;
  int16_t *ring; size_t rcap, rr, rn;
  unsigned rate; double fps;
  /* input */
  volatile uint32_t pad;
  /* run */
  pthread_mutex_t cmu;       /* serializes retro_run / serialize / memory access */
  pthread_t thr; int thr_up; volatile int stop;
  uint64_t frames;
  uint8_t *shadow; size_t shadow_n;
};

static struct pt_fe *G;

static void flog(struct pt_fe *f, const char *fmt, ...)
{
  char b[512];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, sizeof(b), fmt, ap);
  va_end(ap);
  if (f && f->log) f->log(b);
}

/* ---- options ----------------------------------------------------------------------------------------- */
static struct var *var_new(struct pt_fe *f, const char *key)
{
  if (f->nvar >= MAXV) return NULL;
  struct var *v = &f->var[f->nvar++];
  memset(v, 0, sizeof(*v));
  snprintf(v->key, sizeof(v->key), "%s", key);
  return v;
}

static void var_val(struct var *v, const char *val)
{
  size_t n = strlen(v->values);
  if (n + strlen(val) + 2 >= sizeof(v->values)) return;
  if (n) v->values[n++] = '|';
  strcpy(v->values + n, val);
}

static void var_def(struct var *v, const char *def)
{
  if (def && *def) { snprintf(v->def, sizeof(v->def), "%s", def); return; }
  size_t k = strcspn(v->values, "|");
  if (k >= sizeof(v->def)) k = sizeof(v->def) - 1;
  memcpy(v->def, v->values, k);
  v->def[k] = 0;
}

static void vars_from_variables(struct pt_fe *f, const struct retro_variable *vs)
{
  f->nvar = 0;
  for (; vs && vs->key; vs++) {
    struct var *v = var_new(f, vs->key);
    if (!v) break;
    const char *val = vs->value ? vs->value : "";
    const char *semi = strstr(val, "; ");
    if (semi) {
      size_t n = (size_t)(semi - val);
      if (n >= sizeof(v->desc)) n = sizeof(v->desc) - 1;
      memcpy(v->desc, val, n);
      v->desc[n] = 0;
      val = semi + 2;
    } else {
      snprintf(v->desc, sizeof(v->desc), "%s", vs->key);
    }
    snprintf(v->values, sizeof(v->values), "%s", val);
    var_def(v, NULL);
  }
}

static void vars_from_defs(struct pt_fe *f, const struct retro_core_option_definition *d)
{
  f->nvar = 0;
  for (; d && d->key; d++) {
    struct var *v = var_new(f, d->key);
    if (!v) break;
    snprintf(v->desc, sizeof(v->desc), "%s", d->desc ? d->desc : d->key);
    for (int i = 0; i < RETRO_NUM_CORE_OPTION_VALUES_MAX && d->values[i].value; i++) var_val(v, d->values[i].value);
    var_def(v, d->default_value);
  }
}

static void vars_from_defs_v2(struct pt_fe *f, const struct retro_core_option_v2_definition *d)
{
  f->nvar = 0;
  for (; d && d->key; d++) {
    struct var *v = var_new(f, d->key);
    if (!v) break;
    snprintf(v->desc, sizeof(v->desc), "%s", d->desc ? d->desc : d->key);
    for (int i = 0; i < RETRO_NUM_CORE_OPTION_VALUES_MAX && d->values[i].value; i++) var_val(v, d->values[i].value);
    var_def(v, d->default_value);
  }
}

static const char *ov_find(struct pt_fe *f, const char *key)
{
  for (unsigned i = 0; i < f->nov; i++) if (!strcmp(f->ov[i].key, key)) return f->ov[i].val;
  for (unsigned i = 0; i < f->ninit; i++) if (!strcmp(f->init[i].key, key)) return f->init[i].val;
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

static void opts_path(struct pt_fe *f, char *out, size_t n) { snprintf(out, n, "%s/%s.opts", f->savedir, f->corename); }

static void opts_parse(const char *text, struct ov *dst, unsigned *n)
{
  char *t = strdup(text), *save = NULL;
  for (char *l = t ? strtok_r(t, "\n", &save) : NULL; l; l = strtok_r(NULL, "\n", &save)) {
    char *eq = strchr(l, '=');
    size_t len = strlen(l);
    while (len && (l[len - 1] == '\r')) l[--len] = 0;
    if (!eq || eq == l || *n >= MAXOV) continue;
    *eq = 0;
    snprintf(dst[*n].key, sizeof(dst[*n].key), "%s", l);
    snprintf(dst[*n].val, sizeof(dst[*n].val), "%s", eq + 1);
    (*n)++;
  }
  free(t);
}

static void opts_load(struct pt_fe *f)
{
  char p[1300];
  opts_path(f, p, sizeof(p));
  FILE *fp = fopen(p, "rb");
  if (!fp) return;
  char *b = calloc(1, 65536);
  if (b) { size_t n = fread(b, 1, 65535, fp); b[n] = 0; opts_parse(b, f->ov, &f->nov); free(b); }
  fclose(fp);
}

static void opts_store(struct pt_fe *f)
{
  char p[1300], tmp[1320];
  opts_path(f, p, sizeof(p));
  snprintf(tmp, sizeof(tmp), "%s.tmp", p);
  FILE *fp = fopen(tmp, "wb");
  if (!fp) return;
  for (unsigned i = 0; i < f->nov; i++) fprintf(fp, "%s=%s\n", f->ov[i].key, f->ov[i].val);
  fclose(fp);
  rename(tmp, p);
}

int pt_fe_set_option(struct pt_fe *f, const char *key, const char *val)
{
  if (!f || !key || !val) return -1;
  int rc = -1;
  pthread_mutex_lock(&f->omu);
  const struct var *v = NULL;
  for (unsigned i = 0; i < f->nvar; i++) if (!strcmp(f->var[i].key, key)) v = &f->var[i];
  if (v && value_ok(v->values, val) && strlen(val) < sizeof(f->ov[0].val)) {
    unsigned i;
    for (i = 0; i < f->nov; i++) if (!strcmp(f->ov[i].key, key)) break;
    if (i < MAXOV) {
      if (i == f->nov) { f->nov++; snprintf(f->ov[i].key, sizeof(f->ov[i].key), "%s", key); }
      snprintf(f->ov[i].val, sizeof(f->ov[i].val), "%s", val);
      f->var_dirty = 1;
      opts_store(f);
      rc = 0;
    }
  }
  pthread_mutex_unlock(&f->omu);
  return rc;
}

static void jadd(char **b, size_t *n, size_t *cap, const char *s)
{
  size_t k = strlen(s);
  if (*n + k + 1 > *cap) {
    *cap = (*n + k + 1) * 2;
    *b = realloc(*b, *cap);
  }
  memcpy(*b + *n, s, k + 1);
  *n += k;
}

static void jstr(char **b, size_t *n, size_t *cap, const char *s)
{
  jadd(b, n, cap, "\"");
  for (; *s; s++) {
    char t[8];
    if (*s == '"' || *s == '\\') { t[0] = '\\'; t[1] = *s; t[2] = 0; }
    else if ((unsigned char)*s < 0x20) snprintf(t, sizeof(t), "\\u%04x", (unsigned char)*s);
    else { t[0] = *s; t[1] = 0; }
    jadd(b, n, cap, t);
  }
  jadd(b, n, cap, "\"");
}

char *pt_fe_options_json(struct pt_fe *f)
{
  size_t n = 0, cap = 1024;
  char *b = malloc(cap);
  if (!b) return NULL;
  b[0] = 0;
  jadd(&b, &n, &cap, "[");
  pthread_mutex_lock(&f->omu);
  for (unsigned i = 0; i < f->nvar; i++) {
    const struct var *v = &f->var[i];
    const char *cur = ov_find(f, v->key);
    char vals[512], *s, *t;
    if (i) jadd(&b, &n, &cap, ",");
    jadd(&b, &n, &cap, "{\"key\":"); jstr(&b, &n, &cap, v->key);
    jadd(&b, &n, &cap, ",\"desc\":"); jstr(&b, &n, &cap, v->desc);
    jadd(&b, &n, &cap, ",\"values\":[");
    snprintf(vals, sizeof(vals), "%s", v->values);
    for (s = vals; s; s = t ? t + 1 : NULL) {
      t = strchr(s, '|');
      if (t) *t = 0;
      if (s != vals) jadd(&b, &n, &cap, ",");
      jstr(&b, &n, &cap, s);
    }
    jadd(&b, &n, &cap, "],\"cur\":"); jstr(&b, &n, &cap, cur && value_ok(v->values, cur) ? cur : v->def);
    jadd(&b, &n, &cap, ",\"def\":"); jstr(&b, &n, &cap, v->def);
    jadd(&b, &n, &cap, "}");
  }
  pthread_mutex_unlock(&f->omu);
  jadd(&b, &n, &cap, "]");
  return b;
}

/* ---- libretro callbacks ------------------------------------------------------------------------------- */
static void lr_log(enum retro_log_level l, const char *fmt, ...)
{
  char b[480];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, sizeof(b), fmt, ap);
  va_end(ap);
  size_t n = strlen(b);
  while (n && (b[n - 1] == '\n' || b[n - 1] == '\r')) b[--n] = 0;
  if (l >= RETRO_LOG_WARN) flog(G, "core: %s", b);
}

static void set_geometry(struct pt_fe *f, const struct retro_game_geometry *g)
{
  if (!g) return;
  pthread_mutex_lock(&f->vmu);
  f->aspect1000 = g->aspect_ratio > 0.1f ? (unsigned)(g->aspect_ratio * 1000.0f + 0.5f)
                                          : (g->base_height ? (unsigned)(1000.0 * g->base_width / g->base_height) : 0);
  pthread_mutex_unlock(&f->vmu);
}

static bool cb_env(unsigned cmd, void *data)
{
  struct pt_fe *f = G;
  if (!f) return false;
  switch (cmd & 0xFFFF) {
  case RETRO_ENVIRONMENT_SET_VARIABLES:
    pthread_mutex_lock(&f->omu); vars_from_variables(f, data); pthread_mutex_unlock(&f->omu);
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
    pthread_mutex_lock(&f->omu); vars_from_defs(f, data); pthread_mutex_unlock(&f->omu);
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL:
    pthread_mutex_lock(&f->omu); vars_from_defs(f, ((const struct retro_core_options_intl *)data)->us); pthread_mutex_unlock(&f->omu);
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2: {
    const struct retro_core_options_v2 *o = data;
    pthread_mutex_lock(&f->omu); vars_from_defs_v2(f, o ? o->definitions : NULL); pthread_mutex_unlock(&f->omu);
    return true;
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL: {
    const struct retro_core_options_v2_intl *o = data;
    pthread_mutex_lock(&f->omu); vars_from_defs_v2(f, o && o->us ? o->us->definitions : NULL); pthread_mutex_unlock(&f->omu);
    return true;
  }
  case RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
    *(unsigned *)data = 2;
    return true;
  case RETRO_ENVIRONMENT_GET_VARIABLE: {
    struct retro_variable *v = data;
    const char *r = NULL;
    pthread_mutex_lock(&f->omu);
    if (v && v->key) {
      r = ov_find(f, v->key);
      if (!r) for (unsigned i = 0; i < f->nvar; i++) if (!strcmp(f->var[i].key, v->key)) { r = f->var[i].def; break; }
      v->value = r;
    }
    pthread_mutex_unlock(&f->omu);
    return r != NULL;
  }
  case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
    pthread_mutex_lock(&f->omu);
    *(bool *)data = f->var_dirty != 0;
    f->var_dirty = 0;
    pthread_mutex_unlock(&f->omu);
    return true;
  case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
  case RETRO_ENVIRONMENT_GET_CORE_ASSETS_DIRECTORY:
    *(const char **)data = f->sysdir;
    return true;
  case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
    *(const char **)data = f->savedir;
    return true;
  case RETRO_ENVIRONMENT_GET_LIBRETRO_PATH:
    *(const char **)data = f->core_path;
    return true;
  case RETRO_ENVIRONMENT_GET_LANGUAGE:
    *(unsigned *)data = (unsigned)f->language;
    return true;
  case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: {
    enum retro_pixel_format p = *(const enum retro_pixel_format *)data;
    if (p != RETRO_PIXEL_FORMAT_RGB565 && p != RETRO_PIXEL_FORMAT_XRGB8888 && p != RETRO_PIXEL_FORMAT_0RGB1555)
      return false;
    f->fmt = p;
    return true;
  }
  case RETRO_ENVIRONMENT_GET_CAN_DUPE:
    *(bool *)data = true;
    return true;
  case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
    ((struct retro_log_callback *)data)->log = lr_log;
    return true;
  case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
  case RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS:   /* the on-screen pad / gamepad map is per system, not per core */
  case RETRO_ENVIRONMENT_SET_CONTROLLER_INFO:
  case RETRO_ENVIRONMENT_SET_PERFORMANCE_LEVEL:
  case RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME:
  case RETRO_ENVIRONMENT_SET_MEMORY_MAPS:
  case RETRO_ENVIRONMENT_SET_SERIALIZATION_QUIRKS:
  case RETRO_ENVIRONMENT_SET_MINIMUM_AUDIO_LATENCY:
  case RETRO_ENVIRONMENT_SET_ROTATION:
    return true;
  case RETRO_ENVIRONMENT_SET_MESSAGE: {
    const struct retro_message *m = data;
    if (m && m->msg) flog(f, "core message: %s", m->msg);
    return true;
  }
  case RETRO_ENVIRONMENT_SET_GEOMETRY:
    set_geometry(f, data);
    return true;
  case RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO: {
    const struct retro_system_av_info *av = data;
    if (av) {
      if (av->timing.fps > 1.0) f->fps = av->timing.fps;
      set_geometry(f, &av->geometry);
    }
    return true;
  }
  case RETRO_ENVIRONMENT_SET_HW_RENDER:
    f->hw_refused = 1;
    return false;
  default:
    return false;
  }
}

static void cb_video(const void *d, unsigned w, unsigned h, size_t pitch)
{
  struct pt_fe *f = G;
  if (!f || !d || !w || !h || (size_t)w * h * 4 > MAXFRAME_BYTES) return;     /* NULL = duplicate frame */
  pthread_mutex_lock(&f->vmu);
  if (!f->vbuf) f->vbuf = malloc(MAXFRAME_BYTES);
  if (f->vbuf) {
    if (f->fmt == RETRO_PIXEL_FORMAT_XRGB8888) {
      uint32_t *o = (uint32_t *)f->vbuf;
      for (unsigned y = 0; y < h; y++) {
        const uint32_t *s = (const uint32_t *)((const uint8_t *)d + y * pitch);
        for (unsigned x = 0; x < w; x++) {
          uint32_t p = s[x];
          *o++ = 0xFF000000u | (p & 0xFF) << 16 | (p & 0xFF00) | (p >> 16 & 0xFF);   /* bytes R G B A */
        }
      }
      f->vfmt = 1;
    } else if (f->fmt == RETRO_PIXEL_FORMAT_RGB565) {
      for (unsigned y = 0; y < h; y++) memcpy(f->vbuf + (size_t)y * w * 2, (const uint8_t *)d + y * pitch, (size_t)w * 2);
      f->vfmt = 0;
    } else {
      uint16_t *o = (uint16_t *)f->vbuf;
      for (unsigned y = 0; y < h; y++) {
        const uint16_t *s = (const uint16_t *)((const uint8_t *)d + y * pitch);
        for (unsigned x = 0; x < w; x++)
          *o++ = (uint16_t)((s[x] << 1 & 0xFFC0) | (s[x] >> 4 & 0x20) | (s[x] & 0x1F));
      }
      f->vfmt = 0;
    }
    f->vw = w; f->vh = h; f->vseq++;
  }
  pthread_mutex_unlock(&f->vmu);
}

static void audio_add(const int16_t *d, size_t n)
{
  struct pt_fe *f = G;
  if (!f || !f->ring) return;
  pthread_mutex_lock(&f->amu);
  for (size_t i = 0; i < n; i++) {
    if (f->rn == f->rcap) { f->rr = (f->rr + 1) % f->rcap; f->rn--; }       /* full: drop the oldest */
    memcpy(f->ring + ((f->rr + f->rn) % f->rcap) * 2, d + i * 2, 4);
    f->rn++;
  }
  pthread_mutex_unlock(&f->amu);
}

static void cb_sample(int16_t l, int16_t r) { int16_t s[2] = { l, r }; audio_add(s, 1); }
static size_t cb_batch(const int16_t *d, size_t n) { audio_add(d, n); return n; }
static void cb_poll(void) {}
static int16_t cb_input(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  (void)idx;
  if (!G || port != 0 || (dev & RETRO_DEVICE_MASK) != RETRO_DEVICE_JOYPAD) return 0;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)(G->pad & 0xFFFF);
  return id < 16 ? (int16_t)((G->pad >> id) & 1) : 0;
}

/* ---- open / close ------------------------------------------------------------------------------------- */
static void mkdirs(const char *p)
{
  char t[1100];
  snprintf(t, sizeof(t), "%s", p);
  for (char *s = t + 1; *s; s++) if (*s == '/') { *s = 0; mkdir(t, 0700); *s = '/'; }
  mkdir(t, 0700);
}

static void sanitize(char *s) { for (; *s; s++) if (!((*s >= 'a' && *s <= 'z') || (*s >= 'A' && *s <= 'Z') || (*s >= '0' && *s <= '9') || *s == '_' || *s == '-' || *s == '.')) *s = '_'; }

#define SYM(var, name) do { *(void **)&(var) = dlsym(f->h, name); } while (0)

struct pt_fe *pt_fe_open(const struct pt_fe_cfg *c, char *err, size_t el)
{
  if (G) { snprintf(err, el, "another game is running"); return NULL; }
  struct pt_fe *f = calloc(1, sizeof(*f));
  if (!f) { snprintf(err, el, "out of memory"); return NULL; }
  pthread_mutex_init(&f->omu, NULL); pthread_mutex_init(&f->vmu, NULL);
  pthread_mutex_init(&f->amu, NULL); pthread_mutex_init(&f->cmu, NULL);
  snprintf(f->core_path, sizeof(f->core_path), "%s", c->core_path);
  snprintf(f->sysdir, sizeof(f->sysdir), "%s", c->system_dir ? c->system_dir : ".");
  snprintf(f->savedir, sizeof(f->savedir), "%s", c->save_dir ? c->save_dir : ".");
  snprintf(f->key, sizeof(f->key), "%s", c->key && *c->key ? c->key : "game");
  sanitize(f->key);
  f->language = c->language; f->log = c->log; f->fmt = RETRO_PIXEL_FORMAT_0RGB1555;
  mkdirs(f->sysdir); mkdirs(f->savedir);
  if (c->initial_opts) opts_parse(c->initial_opts, f->init, &f->ninit);
  G = f;
  f->h = dlopen(c->core_path, RTLD_NOW | RTLD_LOCAL);
  if (!f->h) { snprintf(err, el, "load core: %s", dlerror()); goto fail; }
  void (*set_env)(retro_environment_t), (*set_video)(retro_video_refresh_t), (*set_sample)(retro_audio_sample_t);
  void (*set_batch)(retro_audio_sample_batch_t), (*set_poll)(retro_input_poll_t), (*set_input)(retro_input_state_t);
  void (*init)(void), (*sysinfo)(struct retro_system_info *), (*avinfo)(struct retro_system_av_info *);
  SYM(set_env, "retro_set_environment"); SYM(set_video, "retro_set_video_refresh");
  SYM(set_sample, "retro_set_audio_sample"); SYM(set_batch, "retro_set_audio_sample_batch");
  SYM(set_poll, "retro_set_input_poll"); SYM(set_input, "retro_set_input_state");
  SYM(init, "retro_init"); SYM(sysinfo, "retro_get_system_info"); SYM(avinfo, "retro_get_system_av_info");
  SYM(f->run, "retro_run"); SYM(f->load_game, "retro_load_game"); SYM(f->ser_size, "retro_serialize_size");
  SYM(f->ser, "retro_serialize"); SYM(f->unser, "retro_unserialize"); SYM(f->mem_data, "retro_get_memory_data");
  SYM(f->mem_size, "retro_get_memory_size"); SYM(f->unload, "retro_unload_game"); SYM(f->deinit, "retro_deinit");
  if (!set_env || !set_video || !set_sample || !set_batch || !set_poll || !set_input || !init || !sysinfo || !avinfo ||
      !f->run || !f->load_game || !f->ser_size || !f->ser || !f->unser || !f->mem_data || !f->mem_size) {
    snprintf(err, el, "not a libretro core"); goto fail;
  }
  struct retro_system_info si;
  memset(&si, 0, sizeof(si));
  sysinfo(&si);
  snprintf(f->corename, sizeof(f->corename), "%s", si.library_name ? si.library_name : "core");
  sanitize(f->corename);
  opts_load(f);
  set_env(cb_env); set_video(cb_video); set_sample(cb_sample); set_batch(cb_batch);
  set_poll(cb_poll); set_input(cb_input);
  init();
  struct retro_game_info gi = { c->rom_path, NULL, 0, NULL };
  if (!si.need_fullpath) {
    FILE *fp = fopen(c->rom_path, "rb");
    long n = 0;
    if (fp) { fseek(fp, 0, SEEK_END); n = ftell(fp); fseek(fp, 0, SEEK_SET); }
    void *buf = n > 0 && n <= (128L << 20) ? malloc((size_t)n) : NULL;
    if (!buf || fread(buf, 1, (size_t)n, fp) != (size_t)n) {
      if (fp) fclose(fp);
      free(buf); snprintf(err, el, "cannot read the game"); goto fail_init;
    }
    fclose(fp);
    gi.data = buf; gi.size = (size_t)n;
  }
  bool ok = f->load_game(&gi);
  free((void *)gi.data);       /* cores copy it (need_fullpath = false means they must not keep the pointer) */
  if (!ok || f->hw_refused) { snprintf(err, el, f->hw_refused ? "hardware-rendered cores are not supported" : "the core refused the game"); goto fail_init; }
  struct retro_system_av_info av;
  memset(&av, 0, sizeof(av));
  avinfo(&av);
  f->fps = av.timing.fps > 1.0 ? av.timing.fps : 60.0;
  f->rate = av.timing.sample_rate > 0 ? (unsigned)(av.timing.sample_rate + 0.5) : 32768;
  set_geometry(f, &av.geometry);
  f->rcap = f->rate / 2 + 4096;
  f->ring = malloc(f->rcap * 4);
  if (!f->ring) { snprintf(err, el, "out of memory"); goto fail_init; }
  /* battery RAM from the app storage */
  size_t sn = f->mem_size(RETRO_MEMORY_SAVE_RAM);
  if (sn) {
    char p[1300];
    snprintf(p, sizeof(p), "%s/%s.srm", f->savedir, f->key);
    void *m = f->mem_data(RETRO_MEMORY_SAVE_RAM);
    FILE *fp = m ? fopen(p, "rb") : NULL;
    if (fp) { size_t got = fread(m, 1, sn, fp); fclose(fp); flog(f, "SRAM loaded (%zu bytes)", got); }
    f->shadow = malloc(sn);
    if (f->shadow && m) { memcpy(f->shadow, m, sn); f->shadow_n = sn; }
  }
  flog(f, "%s: %.3f fps, %u Hz", f->corename, f->fps, f->rate);
  return f;
fail_init:
  if (f->unload) f->unload();
  if (f->deinit) f->deinit();
fail:
  if (f->h) dlclose(f->h);
  G = NULL;
  free(f->ring); free(f->vbuf); free(f->shadow); free(f);
  return NULL;
}

int pt_fe_save_sram(struct pt_fe *f)
{
  pthread_mutex_lock(&f->cmu);
  size_t sn = f->mem_size(RETRO_MEMORY_SAVE_RAM);
  void *m = sn ? f->mem_data(RETRO_MEMORY_SAVE_RAM) : NULL;
  int rc = 1;
  if (m) {
    char p[1300], t[1320];
    snprintf(p, sizeof(p), "%s/%s.srm", f->savedir, f->key);
    snprintf(t, sizeof(t), "%s.tmp", p);
    FILE *fp = fopen(t, "wb");
    rc = -1;
    if (fp) {
      int ok = fwrite(m, 1, sn, fp) == sn;
      ok = fclose(fp) == 0 && ok;
      if (ok && rename(t, p) == 0) {
        rc = 0;
        if (f->shadow && f->shadow_n == sn) memcpy(f->shadow, m, sn);
      }
    }
  }
  pthread_mutex_unlock(&f->cmu);
  return rc;
}

void pt_fe_close(struct pt_fe *f)
{
  if (!f) return;
  pt_fe_stop(f);
  pt_fe_save_sram(f);
  if (f->unload) f->unload();
  if (f->deinit) f->deinit();
  /* the library stays mapped: several cores do not survive dlclose + reload in one process */
  G = NULL;
  free(f->ring); free(f->vbuf); free(f->shadow);
  free(f);
}

/* ---- running ----------------------------------------------------------------------------------------- */
int pt_fe_run_frame(struct pt_fe *f)
{
  pthread_mutex_lock(&f->cmu);
  f->run();
  f->frames++;
  pthread_mutex_unlock(&f->cmu);
  return 0;
}

static void ts_add(struct timespec *t, long ns)
{
  t->tv_nsec += ns;
  while (t->tv_nsec >= 1000000000L) { t->tv_nsec -= 1000000000L; t->tv_sec++; }
}

static void *thread_main(void *a)
{
  struct pt_fe *f = a;
  struct timespec next, now;
  clock_gettime(CLOCK_MONOTONIC, &next);
  const long period = (long)(1e9 / f->fps);
  while (!f->stop) {
    pt_fe_run_frame(f);
    if (f->frames % 600 == 0 && f->shadow) {             /* battery RAM changed: write it (about every 10 s) */
      pthread_mutex_lock(&f->cmu);
      void *m = f->mem_data(RETRO_MEMORY_SAVE_RAM);
      int dirty = m && memcmp(m, f->shadow, f->shadow_n) != 0;
      pthread_mutex_unlock(&f->cmu);
      if (dirty) pt_fe_save_sram(f);
    }
    ts_add(&next, period);
    clock_gettime(CLOCK_MONOTONIC, &now);
    long late = (now.tv_sec - next.tv_sec) * 1000000000L + (now.tv_nsec - next.tv_nsec);
    if (late > 100000000L) next = now;                    /* more than 100 ms behind: do not try to catch up */
    else clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
  }
  return NULL;
}

int pt_fe_start(struct pt_fe *f)
{
  if (f->thr_up) return 0;
  f->stop = 0;
  if (pthread_create(&f->thr, NULL, thread_main, f)) return -1;
  f->thr_up = 1;
  return 0;
}

void pt_fe_stop(struct pt_fe *f)
{
  if (!f->thr_up) return;
  f->stop = 1;
  pthread_join(f->thr, NULL);
  f->thr_up = 0;
}

void pt_fe_set_input(struct pt_fe *f, uint32_t pad) { f->pad = pad; }

int pt_fe_frame(struct pt_fe *f, void *dst, size_t cap, unsigned *w, unsigned *h, int *fmt, unsigned *aspect)
{
  int r = 0;
  pthread_mutex_lock(&f->vmu);
  if (f->vbuf && f->vseq != f->vseen) {
    size_t n = (size_t)f->vw * f->vh * (f->vfmt ? 4 : 2);
    if (n <= cap) {
      memcpy(dst, f->vbuf, n);
      *w = f->vw; *h = f->vh; *fmt = f->vfmt;
      *aspect = f->aspect1000 ? f->aspect1000 : (unsigned)(1000.0 * f->vw / f->vh);
      f->vseen = f->vseq;
      r = 1;
    }
  }
  pthread_mutex_unlock(&f->vmu);
  return r;
}

size_t pt_fe_audio_read(struct pt_fe *f, int16_t *dst, size_t frames)
{
  size_t n = 0;
  pthread_mutex_lock(&f->amu);
  while (n < frames && f->rn) {
    memcpy(dst + n * 2, f->ring + f->rr * 2, 4);
    f->rr = (f->rr + 1) % f->rcap; f->rn--; n++;
  }
  pthread_mutex_unlock(&f->amu);
  return n;
}

unsigned pt_fe_audio_rate(struct pt_fe *f) { return f->rate; }
double pt_fe_fps(struct pt_fe *f) { return f->fps; }
uint64_t pt_fe_frames(struct pt_fe *f) { return f->frames; }
const char *pt_fe_core_name(struct pt_fe *f) { return f->corename; }

/* ---- save states -------------------------------------------------------------------------------------- */
static void st_path(struct pt_fe *f, int slot, char *out, size_t n) { snprintf(out, n, "%s/%s.st%d", f->savedir, f->key, slot); }

int pt_fe_has_state(struct pt_fe *f, int slot)
{
  char p[1300];
  struct stat s;
  st_path(f, slot, p, sizeof(p));
  return stat(p, &s) == 0 && s.st_size > 0;
}

int pt_fe_save_state(struct pt_fe *f, int slot)
{
  int rc = -1;
  pthread_mutex_lock(&f->cmu);
  size_t n = f->ser_size();
  void *b = n ? malloc(n) : NULL;
  if (b && f->ser(b, n)) {
    char p[1300], t[1320];
    st_path(f, slot, p, sizeof(p));
    snprintf(t, sizeof(t), "%s.tmp", p);
    FILE *fp = fopen(t, "wb");
    if (fp) {
      int ok = fwrite(b, 1, n, fp) == n;
      ok = fclose(fp) == 0 && ok;
      if (ok && rename(t, p) == 0) rc = 0;
    }
  }
  pthread_mutex_unlock(&f->cmu);
  free(b);
  return rc;
}

int pt_fe_load_state(struct pt_fe *f, int slot)
{
  char p[1300];
  st_path(f, slot, p, sizeof(p));
  FILE *fp = fopen(p, "rb");
  if (!fp) return -1;
  fseek(fp, 0, SEEK_END);
  long n = ftell(fp);
  fseek(fp, 0, SEEK_SET);
  void *b = n > 0 && n < (256L << 20) ? malloc((size_t)n) : NULL;
  int rc = -1;
  if (b && fread(b, 1, (size_t)n, fp) == (size_t)n) {
    pthread_mutex_lock(&f->cmu);
    rc = f->unser(b, (size_t)n) ? 0 : -1;
    pthread_mutex_unlock(&f->cmu);
  }
  fclose(fp);
  free(b);
  return rc;
}
