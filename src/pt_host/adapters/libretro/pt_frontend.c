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
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "libretro.h"
#include "pt_frontend.h"

#define MAXV 256
#define MAXOV 256
#define MAXFRAME_BYTES (4096u * 2160u * 4u)     /* PS1 and N64 drawn larger than they were */
#define DRC_MAX_SKEW 0.005 /* RetroArch-style +-0.5% dynamic rate control */

struct var { char key[64], desc[128], values[2048], def[64]; };
struct ov { char key[64], val[64]; };
struct fe_vslot {
  uint8_t *buf;
  size_t cap;
  unsigned w, h, aspect1000;
  int fmt;
  uint32_t seq;
};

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
  struct var *var; unsigned nvar;
  struct ov ov[MAXOV]; unsigned nov;
  struct ov init[MAXOV]; unsigned ninit;
  int var_dirty;
  /* video: wait-free triple-buffer hand-off (producer never locks vcons_mu) */
  struct fe_vslot vslot[3];
  int vprod, vcons, vcons_unread;
  uint32_t vmail;            /* atomic: (buf_idx << 1) | dirty_bit */
  uint32_t vseq;
  unsigned aspect1000;       /* atomic */
  pthread_mutex_t vcons_mu;  /* consumer-only lock */
  uintptr_t frame_cb;        /* atomic: void (*)(void *) */
  uintptr_t frame_cb_ctx;    /* atomic: void * */
  /* audio: short ring + audio-driven pacing + linear resampler + +-0.5% DRC */
  pthread_mutex_t amu;
  pthread_cond_t acond_space; /* CLOCK_MONOTONIC: wakes emu thread when ring < high_water or stop */
  pthread_cond_t acond_data;  /* CLOCK_MONOTONIC: wakes audio thread when ring > 0 or stop/wake */
  int16_t *ring; size_t rcap, rr, rn;
  unsigned rate, out_rate;
  int out_rate_custom;
  unsigned high_water_ms, max_q_ms;
  size_t high_water, max_q;
  int64_t audio_active_ns;
  unsigned dev_queued, dev_buf;
  int resamp_init, drc_init;
  int16_t prev_l, prev_r;
  double rpos, avg_q, drc_ratio;
  size_t frame_audio_in;
  int audio_wake, loop_active;
  double fps;
  uint32_t measured_fps_x100; /* atomic */
  /* input: atomic latest pad sampled immediately before retro_run / on cb_poll */
  uint32_t pad;               /* atomic */
  uintptr_t ext_pad;          /* atomic: const uint32_t * */
  uint32_t pad_frame;         /* snapshot for current retro_run() */
  uintptr_t ext_sticks;       /* atomic: const uint64_t * */
  uint64_t sticks_frame;      /* the same snapshot of the sticks */
  /* run */
  pthread_mutex_t cmu;        /* serializes retro_run / serialize / memory access */
  pthread_t thr; int thr_up; int stop; /* stop is atomic */
  uint64_t frames;            /* atomic */
  uint8_t *shadow; size_t shadow_n;
  /* OSD messages */
  pthread_mutex_t mmu;
  char msgs[8][160]; unsigned mhead, mtail;
};

static struct pt_fe *G;

static int64_t now_ns(void)
{
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (int64_t)t.tv_sec * 1000000000LL + (int64_t)t.tv_nsec;
}

static void ts_add(struct timespec *t, int64_t ns)
{
  int64_t total = (int64_t)t->tv_nsec + ns;
  t->tv_sec += (time_t)(total / 1000000000LL);
  total %= 1000000000LL;
  if (total < 0) { total += 1000000000LL; t->tv_sec--; }
  t->tv_nsec = (long)total;
}

static void audio_recompute_limits(struct pt_fe *f)
{
  unsigned orate = f->out_rate ? f->out_rate : (f->rate ? f->rate : 32768u);
  unsigned hw_ms = f->high_water_ms ? f->high_water_ms : 12u;
  unsigned mx_ms = f->max_q_ms ? f->max_q_ms : 36u;
  double frame_ms = f->fps > 1.0 ? 1000.0 / f->fps : 16.67;
  unsigned min_mx = hw_ms + (unsigned)(frame_ms + 4.0);
  if (mx_ms < min_mx) mx_ms = min_mx;
  f->high_water = (size_t)((uint64_t)orate * hw_ms / 1000u);
  f->max_q = (size_t)((uint64_t)orate * mx_ms / 1000u);
  if (f->high_water < 64u) f->high_water = 64u;
  if (f->max_q < f->high_water + 128u) f->max_q = f->high_water + 128u;
  f->drc_init = 0;
  size_t want_cap = (size_t)orate / 2u + 8192u;
  if (f->max_q + 4096u > want_cap) want_cap = f->max_q + 4096u;
  if (want_cap > f->rcap) {
    int16_t *nr = malloc(want_cap * 4u);
    if (nr) {
      size_t keep = f->ring ? f->rn : 0u;
      for (size_t i = 0; i < keep; i++) {
        size_t src = (f->rr + i) % f->rcap;
        nr[i * 2] = f->ring[src * 2];
        nr[i * 2 + 1] = f->ring[src * 2 + 1];
      }
      free(f->ring);
      f->ring = nr;
      f->rcap = want_cap;
      f->rr = 0;
      f->rn = keep;
    }
  }
}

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
#define OPT_CACHE_MAX 8
static pthread_mutex_t g_oc_mu = PTHREAD_MUTEX_INITIALIZER;
static struct {
  char path[1024];
  int lang;
  struct var *var;
  unsigned nvar;
} g_oc[OPT_CACHE_MAX];

static void opt_cache_save(const struct pt_fe *f)
{
  if (!f->var || !f->nvar) return;
  pthread_mutex_lock(&g_oc_mu);
  int slot = -1;
  for (int i = 0; i < OPT_CACHE_MAX; i++) {
    if (!strcmp(g_oc[i].path, f->core_path) && g_oc[i].lang == f->language) { slot = i; break; }
    if (slot < 0 && !g_oc[i].path[0]) slot = i;
  }
  if (slot < 0) slot = 0;
  struct var *cp = malloc(sizeof(*cp) * f->nvar);
  if (cp) {
    memcpy(cp, f->var, sizeof(*cp) * f->nvar);
    free(g_oc[slot].var);
    g_oc[slot].var = cp;
    g_oc[slot].nvar = f->nvar;
    g_oc[slot].lang = f->language;
    snprintf(g_oc[slot].path, sizeof(g_oc[slot].path), "%s", f->core_path);
  }
  pthread_mutex_unlock(&g_oc_mu);
}

static void opt_cache_restore(struct pt_fe *f)
{
  pthread_mutex_lock(&g_oc_mu);
  int exact = -1, any = -1;
  for (int i = 0; i < OPT_CACHE_MAX; i++) {
    if (!g_oc[i].var || !g_oc[i].nvar || strcmp(g_oc[i].path, f->core_path)) continue;
    if (g_oc[i].lang == f->language) { exact = i; break; }
    if (any < 0) any = i;
  }
  int slot = exact >= 0 ? exact : any;
  if (slot >= 0) {
    if (!f->var) f->var = calloc(MAXV, sizeof(*f->var));
    if (f->var) {
      unsigned n = g_oc[slot].nvar < MAXV ? g_oc[slot].nvar : MAXV;
      memcpy(f->var, g_oc[slot].var, sizeof(*f->var) * n);
      f->nvar = n;
    }
  }
  pthread_mutex_unlock(&g_oc_mu);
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

static struct var *var_new(struct pt_fe *f, const char *key)
{
  if (!f->var) {
    f->var = calloc(MAXV, sizeof(*f->var));
    if (!f->var) return NULL;
  }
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
  if (!vs || !vs->key) return;
  f->nvar = 0;
  for (; vs->key; vs++) {
    struct var *v = var_new(f, vs->key);
    if (!v) break;
    const char *val = vs->value ? vs->value : "";
    const char *semi = strstr(val, "; ");
    if (semi) {
      size_t n = (size_t)(semi - val);
      char tmp[160];
      if (n >= sizeof(tmp)) n = sizeof(tmp) - 1;
      memcpy(tmp, val, n);
      tmp[n] = 0;
      copy_utf8(v->desc, sizeof(v->desc), tmp);
      val = semi + 2;
    } else {
      copy_utf8(v->desc, sizeof(v->desc), vs->key);
    }
    snprintf(v->values, sizeof(v->values), "%s", val);
    var_def(v, NULL);
  }
}

static void vars_from_defs(struct pt_fe *f, const struct retro_core_option_definition *d,
                           const struct retro_core_option_definition *local)
{
  if (!d) d = local;
  if (!d || !d->key) return;
  f->nvar = 0;
  for (; d->key; d++) {
    struct var *v = var_new(f, d->key);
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

static void vars_from_defs_v2(struct pt_fe *f, const struct retro_core_option_v2_definition *d,
                              const struct retro_core_option_v2_definition *local)
{
  if (!d) d = local;
  if (!d || !d->key) return;
  f->nvar = 0;
  for (; d->key; d++) {
    struct var *v = var_new(f, d->key);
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

static void jadd_n(char **b, size_t *n, size_t *cap, const char *s, size_t k)
{
  if (!*b) return;
  if (*n + k + 1 > *cap) {
    size_t ncap = (*n + k + 1) * 2;
    char *nb = realloc(*b, ncap);
    if (!nb) { free(*b); *b = NULL; return; }
    *b = nb;
    *cap = ncap;
  }
  memcpy(*b + *n, s, k);
  *n += k;
  (*b)[*n] = 0;
}

static void jadd(char **b, size_t *n, size_t *cap, const char *s) { jadd_n(b, n, cap, s, strlen(s)); }

static void jstr_n(char **b, size_t *n, size_t *cap, const char *s, size_t len)
{
  jadd_n(b, n, cap, "\"", 1);
  for (size_t i = 0; i < len && *b; i++) {
    unsigned char ch = (unsigned char)s[i];
    char t[8];
    if (ch == '"' || ch == '\\') { t[0] = '\\'; t[1] = (char)ch; jadd_n(b, n, cap, t, 2); }
    else if (ch < 0x20) { int k = snprintf(t, sizeof(t), "\\u%04x", ch); jadd_n(b, n, cap, t, (size_t)k); }
    else jadd_n(b, n, cap, &s[i], 1);
  }
  jadd_n(b, n, cap, "\"", 1);
}

static void jstr(char **b, size_t *n, size_t *cap, const char *s) { jstr_n(b, n, cap, s, strlen(s)); }

char *pt_fe_options_json(struct pt_fe *f)
{
  size_t n = 0, cap = 2048;
  char *b = malloc(cap);
  if (!b) return NULL;
  b[0] = 0;
  jadd(&b, &n, &cap, "[");
  pthread_mutex_lock(&f->omu);
  int emitted = 0;
  for (unsigned i = 0; i < f->nvar && b; i++) {
    const struct var *v = &f->var[i];
    const char *vlist = v->values[0] ? v->values : v->def;
    if (!vlist[0]) continue;
    const char *cur = ov_find(f, v->key);
    if (emitted++) jadd(&b, &n, &cap, ",");
    jadd(&b, &n, &cap, "{\"key\":"); jstr(&b, &n, &cap, v->key);
    jadd(&b, &n, &cap, ",\"desc\":"); jstr(&b, &n, &cap, v->desc);
    jadd(&b, &n, &cap, ",\"values\":[");
    for (const char *s = vlist, *t; s; s = t ? t + 1 : NULL) {
      t = strchr(s, '|');
      size_t slen = t ? (size_t)(t - s) : strlen(s);
      if (s != vlist) jadd(&b, &n, &cap, ",");
      jstr_n(&b, &n, &cap, s, slen);
    }
    jadd(&b, &n, &cap, "],\"cur\":"); jstr(&b, &n, &cap, cur && value_ok(vlist, cur) ? cur : v->def);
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
  unsigned asp = g->aspect_ratio > 0.1f ? (unsigned)(g->aspect_ratio * 1000.0f + 0.5f)
                                        : (g->base_height ? (unsigned)(1000.0 * g->base_width / g->base_height) : 0u);
  __atomic_store_n(&f->aspect1000, asp, __ATOMIC_RELEASE);
}

static bool cb_env(unsigned cmd, void *data)
{
  struct pt_fe *f = G;
  if (!f) return false;
  switch (cmd & 0xFFFF) {
  case RETRO_ENVIRONMENT_SET_VARIABLES:
    if (data) { pthread_mutex_lock(&f->omu); vars_from_variables(f, data); pthread_mutex_unlock(&f->omu); }
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
    if (data) { pthread_mutex_lock(&f->omu); vars_from_defs(f, data, NULL); pthread_mutex_unlock(&f->omu); }
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL: {
    const struct retro_core_options_intl *o = data;
    if (o) { pthread_mutex_lock(&f->omu); vars_from_defs(f, o->us, o->local); pthread_mutex_unlock(&f->omu); }
    return true;
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2: {
    const struct retro_core_options_v2 *o = data;
    if (o && o->definitions) { pthread_mutex_lock(&f->omu); vars_from_defs_v2(f, o->definitions, NULL); pthread_mutex_unlock(&f->omu); }
    return true;
  }
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL: {
    const struct retro_core_options_v2_intl *o = data;
    if (o) {
      pthread_mutex_lock(&f->omu);
      vars_from_defs_v2(f, o->us ? o->us->definitions : NULL, o->local ? o->local->definitions : NULL);
      pthread_mutex_unlock(&f->omu);
    }
    return true;
  }
  case RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
    if (data) *(unsigned *)data = 2;
    return true;
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY:
  case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK:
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
  case RETRO_ENVIRONMENT_SET_VARIABLE: {
    const struct retro_variable *v = data;
    if (!v || !v->key || !v->value) return false;
    pthread_mutex_lock(&f->omu);
    unsigned i;
    for (i = 0; i < f->nov; i++) if (!strcmp(f->ov[i].key, v->key)) break;
    if (i < MAXOV) {
      if (i == f->nov) { f->nov++; snprintf(f->ov[i].key, sizeof(f->ov[i].key), "%s", v->key); }
      snprintf(f->ov[i].val, sizeof(f->ov[i].val), "%s", v->value);
      f->var_dirty = 1;
    }
    pthread_mutex_unlock(&f->omu);
    return true;
  }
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
  case RETRO_ENVIRONMENT_GET_USERNAME: {         /* the phone's name in rooms (set by the app), else none */
    const char *n = getenv("PIXELTETHER_NAME");
    if (!n || !*n) return false;
    *(const char **)data = n;
    return true;
  }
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
  case RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE:
    return true;
  case (RETRO_ENVIRONMENT_GET_THROTTLE_STATE & 0xFFFF): {
    struct retro_throttle_state *ts = data;
    if (ts) { ts->mode = RETRO_THROTTLE_NONE; ts->rate = 0.0f; }
    return true;
  }
  case RETRO_ENVIRONMENT_SET_MESSAGE: {
    const struct retro_message *m = data;
    if (m && m->msg && *m->msg) {
      flog(f, "core message: %s", m->msg);
      pthread_mutex_lock(&f->mmu);
      unsigned nt = (f->mtail + 1) & 7u;
      if (nt == f->mhead) f->mhead = (f->mhead + 1) & 7u;
      snprintf(f->msgs[f->mtail], sizeof(f->msgs[0]), "%s", m->msg);
      f->mtail = nt;
      pthread_mutex_unlock(&f->mmu);
    }
    return true;
  }
  case RETRO_ENVIRONMENT_SET_GEOMETRY:
    set_geometry(f, data);
    return true;
  case RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO: {
    const struct retro_system_av_info *av = data;
    if (av) {
      if (av->timing.fps > 1.0) f->fps = av->timing.fps;
      if (av->timing.sample_rate > 0) {
        unsigned nr = (unsigned)(av->timing.sample_rate + 0.5);
        pthread_mutex_lock(&f->amu);
        if (nr != f->rate) {
          f->rate = nr;
          if (!f->out_rate_custom) f->out_rate = nr;
          f->resamp_init = 0;
        }
        audio_recompute_limits(f);
        pthread_mutex_unlock(&f->amu);
      }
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

static uint32_t sample_pad(struct pt_fe *f)
{
  uint32_t *ext = (uint32_t *)__atomic_load_n(&f->ext_pad, __ATOMIC_ACQUIRE);
  return ext ? __atomic_load_n(ext, __ATOMIC_ACQUIRE) : __atomic_load_n(&f->pad, __ATOMIC_ACQUIRE);
}

static uint64_t sample_sticks(struct pt_fe *f)
{
  const uint64_t *p = (const uint64_t *)__atomic_load_n(&f->ext_sticks, __ATOMIC_ACQUIRE);
  return p ? __atomic_load_n(p, __ATOMIC_ACQUIRE) : 0;
}

static void cb_video(const void *d, unsigned w, unsigned h, size_t pitch)
{
  struct pt_fe *f = G;
  if (!f || !d || !w || !h || (size_t)w * h * 4 > MAXFRAME_BYTES) return;     /* NULL = duplicate frame */
  struct fe_vslot *s = &f->vslot[f->vprod];
  const int out_fmt = f->fmt == RETRO_PIXEL_FORMAT_XRGB8888 ? 1 : 0;
  const size_t need = (size_t)w * h * (out_fmt ? 4u : 2u);
  if (need > s->cap) {
    uint8_t *nb = realloc(s->buf, need);
    if (!nb) return;
    s->buf = nb;
    s->cap = need;
  }
  if (out_fmt) {
    uint32_t *o = (uint32_t *)s->buf;
    for (unsigned y = 0; y < h; y++) {
      const uint32_t *src = (const uint32_t *)((const uint8_t *)d + y * pitch);
      for (unsigned x = 0; x < w; x++) {
        uint32_t p = src[x];
        *o++ = 0xFF000000u | (p & 0xFFu) << 16 | (p & 0xFF00u) | ((p >> 16) & 0xFFu);   /* bytes R G B A */
      }
    }
  } else if (f->fmt == RETRO_PIXEL_FORMAT_RGB565) {
    for (unsigned y = 0; y < h; y++) memcpy(s->buf + (size_t)y * w * 2, (const uint8_t *)d + y * pitch, (size_t)w * 2);
  } else {
    uint16_t *o = (uint16_t *)s->buf;
    for (unsigned y = 0; y < h; y++) {
      const uint16_t *src = (const uint16_t *)((const uint8_t *)d + y * pitch);
      for (unsigned x = 0; x < w; x++)
        *o++ = (uint16_t)(((src[x] << 1) & 0xFFC0u) | ((src[x] >> 4) & 0x20u) | (src[x] & 0x1Fu));
    }
  }
  s->w = w;
  s->h = h;
  s->fmt = out_fmt;
  s->seq = ++f->vseq;
  unsigned asp = __atomic_load_n(&f->aspect1000, __ATOMIC_ACQUIRE);
  s->aspect1000 = asp ? asp : (unsigned)(1000.0 * w / h);
  /* Wait-free triple-buffer swap: publish completed frame into mailbox without ever blocking on GL thread */
  uint32_t prev = __atomic_exchange_n(&f->vmail, ((uint32_t)f->vprod << 1) | 1u, __ATOMIC_ACQ_REL);
  f->vprod = (int)(prev >> 1);
  void (*cb)(void *) = (void (*)(void *))__atomic_load_n(&f->frame_cb, __ATOMIC_ACQUIRE);
  if (cb) cb((void *)__atomic_load_n(&f->frame_cb_ctx, __ATOMIC_RELAXED));
}

static void audio_add(const int16_t *d, size_t n)
{
  struct pt_fe *f = G;
  if (!f || !d || !n) return;
  f->frame_audio_in += n;
  pthread_mutex_lock(&f->amu);
  if (!f->ring) { pthread_mutex_unlock(&f->amu); return; }
  const int64_t t = now_ns();
  const int active = f->loop_active && f->audio_active_ns != 0 && (t - f->audio_active_ns < 250000000LL);
  const unsigned in_rate = f->rate ? f->rate : 32768u;
  const unsigned out_rate = f->out_rate ? f->out_rate : in_rate;
  const double drc = active ? f->drc_ratio : 1.0;
  const double step = ((double)in_rate / (double)out_rate) * drc;
  const size_t limit = active ? f->max_q : f->rcap;
  if (active && f->rn > limit) {
    size_t drop = f->rn - limit;
    f->rr = (f->rr + drop) % f->rcap;
    f->rn = limit;
  }
  if (!active && in_rate == out_rate && !f->resamp_init) {
    /* headless / non-resampled path: preserve bit-exact samples */
    for (size_t i = 0; i < n; i++) {
      if (f->rn >= limit && f->rn > 0) { f->rr = (f->rr + 1) % f->rcap; f->rn--; }
      size_t wr = (f->rr + f->rn) % f->rcap;
      f->ring[wr * 2] = d[i * 2];
      f->ring[wr * 2 + 1] = d[i * 2 + 1];
      f->rn++;
    }
  } else {
    if (!f->resamp_init) {
      f->prev_l = d[0];
      f->prev_r = d[1];
      f->rpos = 1.0;
      f->resamp_init = 1;
    }
    while (f->rpos < (double)n) {
      size_t k = (size_t)f->rpos;
      double frac = f->rpos - (double)k;
      int32_t l0 = (k == 0) ? f->prev_l : d[(k - 1) * 2];
      int32_t r0 = (k == 0) ? f->prev_r : d[(k - 1) * 2 + 1];
      int32_t l1 = d[k * 2];
      int32_t r1 = d[k * 2 + 1];
      int32_t ol = l0 + (int32_t)((double)(l1 - l0) * frac);
      int32_t or_ = r0 + (int32_t)((double)(r1 - r0) * frac);
      if (ol > 32767) ol = 32767; else if (ol < -32768) ol = -32768;
      if (or_ > 32767) or_ = 32767; else if (or_ < -32768) or_ = -32768;
      if (f->rn >= limit && f->rn > 0) { f->rr = (f->rr + 1) % f->rcap; f->rn--; }
      size_t wr = (f->rr + f->rn) % f->rcap;
      f->ring[wr * 2] = (int16_t)ol;
      f->ring[wr * 2 + 1] = (int16_t)or_;
      f->rn++;
      f->rpos += step;
    }
    f->prev_l = d[(n - 1) * 2];
    f->prev_r = d[(n - 1) * 2 + 1];
    f->rpos -= (double)n;
  }
  if (f->rn > 0) pthread_cond_signal(&f->acond_data);
  pthread_mutex_unlock(&f->amu);
}

static void cb_sample(int16_t l, int16_t r) { int16_t s[2] = { l, r }; audio_add(s, 1); }
static size_t cb_batch(const int16_t *d, size_t n) { audio_add(d, n); return n; }
static void cb_poll(void) { if (G) { G->pad_frame = sample_pad(G); G->sticks_frame = sample_sticks(G); } }
static int16_t cb_input(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
  if (G && port == 0 && (dev & RETRO_DEVICE_MASK) == RETRO_DEVICE_ANALOG)      /* left x, left y, right x, right y */
    return idx <= RETRO_DEVICE_INDEX_ANALOG_RIGHT && id <= RETRO_DEVICE_ID_ANALOG_Y ? (int16_t)(uint16_t)(G->sticks_frame >> (idx * 32 + id * 16)) : 0;
  if (!G || port != 0 || (dev & RETRO_DEVICE_MASK) != RETRO_DEVICE_JOYPAD) return 0;
  const uint32_t p = G->pad_frame;
  if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)(p & 0xFFFF);
  return id < 16 ? (int16_t)((p >> id) & 1) : 0;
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
  pthread_mutex_init(&f->omu, NULL); pthread_mutex_init(&f->vcons_mu, NULL);
  pthread_mutex_init(&f->amu, NULL); pthread_mutex_init(&f->cmu, NULL);
  pthread_mutex_init(&f->mmu, NULL);
  pthread_condattr_t cattr;
  pthread_condattr_init(&cattr);
  pthread_condattr_setclock(&cattr, CLOCK_MONOTONIC);
  pthread_cond_init(&f->acond_space, &cattr);
  pthread_cond_init(&f->acond_data, &cattr);
  pthread_condattr_destroy(&cattr);
  f->vprod = 0; f->vcons = 1; f->vmail = (2u << 1) | 0u;
  f->drc_ratio = 1.0;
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
  pthread_mutex_lock(&f->omu);
  if (f->nvar > 0) opt_cache_save(f);
  else opt_cache_restore(f);
  pthread_mutex_unlock(&f->omu);
  struct retro_system_av_info av;
  memset(&av, 0, sizeof(av));
  avinfo(&av);
  f->fps = av.timing.fps > 1.0 ? av.timing.fps : 60.0;
  f->rate = av.timing.sample_rate > 0 ? (unsigned)(av.timing.sample_rate + 0.5) : 32768u;
  f->out_rate = f->rate;
  set_geometry(f, &av.geometry);
  pthread_mutex_lock(&f->amu);
  audio_recompute_limits(f);
  pthread_mutex_unlock(&f->amu);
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
  pthread_cond_destroy(&f->acond_space); pthread_cond_destroy(&f->acond_data);
  pthread_mutex_destroy(&f->omu); pthread_mutex_destroy(&f->vcons_mu);
  pthread_mutex_destroy(&f->amu); pthread_mutex_destroy(&f->cmu);
  pthread_mutex_destroy(&f->mmu);
  for (int i = 0; i < 3; i++) free(f->vslot[i].buf);
  free(f->var); free(f->ring); free(f->shadow); free(f);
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
  pthread_cond_destroy(&f->acond_space); pthread_cond_destroy(&f->acond_data);
  pthread_mutex_destroy(&f->omu); pthread_mutex_destroy(&f->vcons_mu);
  pthread_mutex_destroy(&f->amu); pthread_mutex_destroy(&f->cmu);
  pthread_mutex_destroy(&f->mmu);
  for (int i = 0; i < 3; i++) free(f->vslot[i].buf);
  free(f->var); free(f->ring); free(f->shadow);
  free(f);
}

/* ---- running ----------------------------------------------------------------------------------------- */
int pt_fe_run_frame(struct pt_fe *f)
{
  pthread_mutex_lock(&f->cmu);
  f->pad_frame = sample_pad(f);
  f->sticks_frame = sample_sticks(f);
  f->run();
  __atomic_add_fetch(&f->frames, 1, __ATOMIC_RELAXED);
  pthread_mutex_unlock(&f->cmu);
  return 0;
}

void pt_fe_prepare_loop(struct pt_fe *f)
{
  if (!f) return;
  pthread_mutex_lock(&f->amu);
  __atomic_store_n(&f->stop, 0, __ATOMIC_RELEASE);
  f->audio_wake = 0;
  pthread_mutex_unlock(&f->amu);
}

void pt_fe_run_loop(struct pt_fe *f)
{
  if (!f) return;
#ifdef __ANDROID__
  setpriority(PRIO_PROCESS, 0, -8); /* THREAD_PRIORITY_URGENT_DISPLAY */
#endif
  pthread_mutex_lock(&f->amu);
  if (__atomic_load_n(&f->stop, __ATOMIC_ACQUIRE)) {
    pthread_mutex_unlock(&f->amu);
    return;
  }
  f->rr = 0;
  f->rn = 0;
  f->resamp_init = 0;
  f->drc_init = 0;
  f->audio_wake = 0;
  f->loop_active = 1;
  f->drc_ratio = 1.0;
  f->avg_q = (double)f->high_water;
  pthread_mutex_unlock(&f->amu);

  struct timespec next, now;
  clock_gettime(CLOCK_MONOTONIC, &next);
  int64_t fps_t0 = (int64_t)next.tv_sec * 1000000000LL + (int64_t)next.tv_nsec;
  uint64_t fps_f0 = __atomic_load_n(&f->frames, __ATOMIC_RELAXED);

  while (!__atomic_load_n(&f->stop, __ATOMIC_ACQUIRE)) {
    pthread_mutex_lock(&f->amu);
    const size_t q_before = f->rn;
    const unsigned dev_q = f->dev_queued;
    const unsigned dev_b = f->dev_buf;
    pthread_mutex_unlock(&f->amu);

    f->frame_audio_in = 0;
    pt_fe_run_frame(f);

    const uint64_t fr = __atomic_load_n(&f->frames, __ATOMIC_RELAXED);
    const int64_t t_post = now_ns();
    const int64_t dt_fps = t_post - fps_t0;
    if (dt_fps >= 500000000LL) {
      double mfps = (double)(fr - fps_f0) * 1e9 / (double)dt_fps;
      __atomic_store_n(&f->measured_fps_x100, (uint32_t)(mfps * 100.0 + 0.5), __ATOMIC_RELAXED);
      fps_t0 = t_post;
      fps_f0 = fr;
    }

    if (fr % 600 == 0 && f->shadow) {             /* battery RAM changed: write it (about every 10 s) */
      pthread_mutex_lock(&f->cmu);
      void *m = f->mem_data(RETRO_MEMORY_SAVE_RAM);
      int dirty = m && memcmp(m, f->shadow, f->shadow_n) != 0;
      pthread_mutex_unlock(&f->cmu);
      if (dirty) pt_fe_save_sram(f);
    }

    pthread_mutex_lock(&f->amu);
    const int64_t t_now = now_ns();
    const int audio_active = f->audio_active_ns != 0 && (t_now - f->audio_active_ns < 250000000LL)
                             && f->out_rate > 0 && f->frame_audio_in > 0;
    if (audio_active) {
      /* RetroArch-style +-0.5% DRC: regulate midpoint queue level around target */
      const double frame_out = f->fps > 1.0 ? (double)f->out_rate / f->fps : (double)f->out_rate / 60.0;
      const double dev_target = dev_b > 0 ? 0.85 * (double)dev_b : 0.0;
      const double q_target = (double)f->high_water + 0.35 * frame_out + dev_target;
      const double q_mid = 0.5 * ((double)q_before + (double)f->rn) + (double)dev_q;
      if (!f->drc_init) { f->avg_q = q_target; f->drc_init = 1; }
      f->avg_q = f->avg_q * 0.85 + q_mid * 0.15;
      double err = (f->avg_q - q_target) / (q_target > 1.0 ? q_target : 1.0);
      if (err > 1.0) err = 1.0;
      else if (err < -1.0) err = -1.0;
      f->drc_ratio = 1.0 + err * DRC_MAX_SKEW;

      while (!__atomic_load_n(&f->stop, __ATOMIC_ACQUIRE) && f->rn >= f->high_water) {
        if (now_ns() - f->audio_active_ns >= 250000000LL) break;
        struct timespec dl;
        clock_gettime(CLOCK_MONOTONIC, &dl);
        ts_add(&dl, 40000000LL);
        pthread_cond_timedwait(&f->acond_space, &f->amu, &dl);
      }
      pthread_mutex_unlock(&f->amu);
      clock_gettime(CLOCK_MONOTONIC, &next);      /* resync monotonic clock for clean fallback */
    } else {
      f->drc_ratio = 1.0;
      const int64_t period = (int64_t)(1e9 / (f->fps > 1.0 ? f->fps : 60.0));
      ts_add(&next, period);
      clock_gettime(CLOCK_MONOTONIC, &now);
      int64_t late = (int64_t)(now.tv_sec - next.tv_sec) * 1000000000LL + (int64_t)(now.tv_nsec - next.tv_nsec);
      if (late > 100000000LL) {
        next = now;                               /* more than 100 ms behind: do not try to catch up */
      } else {
        while (!__atomic_load_n(&f->stop, __ATOMIC_ACQUIRE)) {
          if (f->audio_active_ns != 0 && (now_ns() - f->audio_active_ns < 250000000LL) && f->rn < f->high_water)
            break;
          clock_gettime(CLOCK_MONOTONIC, &now);
          if (now.tv_sec > next.tv_sec || (now.tv_sec == next.tv_sec && now.tv_nsec >= next.tv_nsec))
            break;
          pthread_cond_timedwait(&f->acond_space, &f->amu, &next);
        }
      }
      pthread_mutex_unlock(&f->amu);
    }
  }
  pthread_mutex_lock(&f->amu);
  f->loop_active = 0;
  f->resamp_init = 0;
  f->drc_init = 0;
  f->drc_ratio = 1.0;
  pthread_cond_broadcast(&f->acond_data);
  pthread_mutex_unlock(&f->amu);
}

static void *thread_main(void *a)
{
  pt_fe_run_loop(a);
  return NULL;
}

int pt_fe_start(struct pt_fe *f)
{
  if (f->thr_up) return 0;
  __atomic_store_n(&f->stop, 0, __ATOMIC_RELEASE);
  if (pthread_create(&f->thr, NULL, thread_main, f)) return -1;
  f->thr_up = 1;
  return 0;
}

void pt_fe_stop(struct pt_fe *f)
{
  if (!f) return;
  __atomic_store_n(&f->stop, 1, __ATOMIC_RELEASE);
  pthread_mutex_lock(&f->amu);
  f->audio_wake = 1;
  pthread_cond_broadcast(&f->acond_space);
  pthread_cond_broadcast(&f->acond_data);
  pthread_mutex_unlock(&f->amu);
  if (f->thr_up) {
    pthread_join(f->thr, NULL);
    f->thr_up = 0;
  }
  pthread_mutex_lock(&f->amu);
  f->audio_active_ns = 0;
  pthread_mutex_unlock(&f->amu);
}

void pt_fe_set_input(struct pt_fe *f, uint32_t pad)
{
  if (f) __atomic_store_n(&f->pad, pad, __ATOMIC_RELEASE);
}

void pt_fe_bind_input(struct pt_fe *f, const uint32_t *atomic_pad)
{
  if (f) __atomic_store_n(&f->ext_pad, (uintptr_t)atomic_pad, __ATOMIC_RELEASE);
}

void pt_fe_bind_sticks(struct pt_fe *f, const uint64_t *atomic_sticks)
{
  if (f) __atomic_store_n(&f->ext_sticks, (uintptr_t)atomic_sticks, __ATOMIC_RELEASE);
}

void pt_fe_set_frame_cb(struct pt_fe *f, void (*cb)(void *ctx), void *ctx)
{
  if (!f) return;
  if (!cb) {
    __atomic_store_n(&f->frame_cb, (uintptr_t)0, __ATOMIC_RELEASE);
    __atomic_store_n(&f->frame_cb_ctx, (uintptr_t)0, __ATOMIC_RELAXED);
  } else {
    __atomic_store_n(&f->frame_cb_ctx, (uintptr_t)ctx, __ATOMIC_RELEASE);
    __atomic_store_n(&f->frame_cb, (uintptr_t)cb, __ATOMIC_RELEASE);
  }
}

int pt_fe_frame(struct pt_fe *f, void *dst, size_t cap, unsigned *w, unsigned *h, int *fmt, unsigned *aspect)
{
  int r = 0;
  pthread_mutex_lock(&f->vcons_mu);
  if (__atomic_load_n(&f->vmail, __ATOMIC_ACQUIRE) & 1u) {
    uint32_t prev = __atomic_exchange_n(&f->vmail, ((uint32_t)f->vcons << 1) | 0u, __ATOMIC_ACQ_REL);
    f->vcons = (int)(prev >> 1);
    f->vcons_unread = 1;
  }
  if (f->vcons_unread) {
    const struct fe_vslot *s = &f->vslot[f->vcons];
    size_t n = (size_t)s->w * s->h * (s->fmt ? 4u : 2u);
    if (s->buf && n > cap) {
      *w = s->w; *h = s->h; *fmt = s->fmt;
      r = -1;
    } else if (s->buf && s->w && s->h) {
      memcpy(dst, s->buf, n);
      *w = s->w; *h = s->h; *fmt = s->fmt;
      *aspect = s->aspect1000 ? s->aspect1000 : (unsigned)(1000.0 * s->w / s->h);
      f->vcons_unread = 0;
      r = 1;
    }
  }
  pthread_mutex_unlock(&f->vcons_mu);
  return r;
}

static size_t audio_pop_locked(struct pt_fe *f, int16_t *dst, size_t frames)
{
  size_t n = f->rn < frames ? f->rn : frames;
  if (n > 0) {
    size_t first = f->rcap - f->rr;
    if (first > n) first = n;
    memcpy(dst, f->ring + f->rr * 2, first * 4u);
    if (n > first) memcpy(dst + first * 2, f->ring, (n - first) * 4u);
    f->rr = (f->rr + n) % f->rcap;
    f->rn -= n;
  }
  return n;
}

size_t pt_fe_audio_read(struct pt_fe *f, int16_t *dst, size_t frames)
{
  if (!f || !dst || !frames) return 0;
  pthread_mutex_lock(&f->amu);
  if (f->loop_active) f->audio_active_ns = now_ns();
  size_t n = audio_pop_locked(f, dst, frames);
  if (f->loop_active && f->rn < f->high_water) pthread_cond_signal(&f->acond_space);
  pthread_mutex_unlock(&f->amu);
  return n;
}

size_t pt_fe_audio_read_wait(struct pt_fe *f, int16_t *dst, size_t frames, int timeout_ms)
{
  if (!f || !dst || !frames) return 0;
  pthread_mutex_lock(&f->amu);
  f->audio_active_ns = now_ns();
  if (f->rn < f->high_water) pthread_cond_signal(&f->acond_space);
  if (f->rn == 0 && timeout_ms > 0 && !__atomic_load_n(&f->stop, __ATOMIC_ACQUIRE) && !f->audio_wake) {
    struct timespec dl;
    clock_gettime(CLOCK_MONOTONIC, &dl);
    ts_add(&dl, (int64_t)timeout_ms * 1000000LL);
    while (f->rn == 0 && !__atomic_load_n(&f->stop, __ATOMIC_ACQUIRE) && !f->audio_wake) {
      if (pthread_cond_timedwait(&f->acond_data, &f->amu, &dl) == ETIMEDOUT) break;
    }
  }
  f->audio_wake = 0;
  size_t n = audio_pop_locked(f, dst, frames);
  f->audio_active_ns = now_ns();
  if (f->rn < f->high_water) pthread_cond_signal(&f->acond_space);
  pthread_mutex_unlock(&f->amu);
  return n;
}

void pt_fe_audio_wake(struct pt_fe *f)
{
  if (!f) return;
  pthread_mutex_lock(&f->amu);
  f->audio_wake = 1;
  pthread_cond_broadcast(&f->acond_data);
  pthread_mutex_unlock(&f->amu);
}

void pt_fe_set_audio_output_rate(struct pt_fe *f, unsigned out_rate)
{
  if (!f) return;
  pthread_mutex_lock(&f->amu);
  if (out_rate >= 8000u && out_rate <= 192000u) {
    f->out_rate = out_rate;
    f->out_rate_custom = 1;
  } else {
    f->out_rate = f->rate;
    f->out_rate_custom = 0;
  }
  f->rr = 0; f->rn = 0; f->resamp_init = 0;
  audio_recompute_limits(f);
  pthread_mutex_unlock(&f->amu);
}

void pt_fe_set_audio_latency(struct pt_fe *f, unsigned high_water_ms, unsigned max_ms)
{
  if (!f) return;
  pthread_mutex_lock(&f->amu);
  f->high_water_ms = high_water_ms;
  f->max_q_ms = max_ms;
  audio_recompute_limits(f);
  pthread_mutex_unlock(&f->amu);
}

void pt_fe_report_audio_device(struct pt_fe *f, unsigned queued_frames, unsigned buf_frames)
{
  if (!f) return;
  pthread_mutex_lock(&f->amu);
  if (f->dev_buf != buf_frames) f->drc_init = 0;
  f->dev_queued = queued_frames;
  f->dev_buf = buf_frames;
  pthread_mutex_unlock(&f->amu);
}

unsigned pt_fe_audio_rate(struct pt_fe *f) { return f->out_rate ? f->out_rate : f->rate; }

double pt_fe_audio_queued_ms(struct pt_fe *f)
{
  if (!f) return 0.0;
  pthread_mutex_lock(&f->amu);
  unsigned orate = f->out_rate ? f->out_rate : f->rate;
  double ms = orate ? (double)f->rn * 1000.0 / (double)orate : 0.0;
  pthread_mutex_unlock(&f->amu);
  return ms;
}

double pt_fe_audio_drc_ratio(struct pt_fe *f)
{
  if (!f) return 1.0;
  pthread_mutex_lock(&f->amu);
  double r = f->drc_ratio;
  pthread_mutex_unlock(&f->amu);
  return r;
}

double pt_fe_fps(struct pt_fe *f) { return f->fps; }
double pt_fe_measured_fps(struct pt_fe *f) { return (double)__atomic_load_n(&f->measured_fps_x100, __ATOMIC_RELAXED) / 100.0; }
uint64_t pt_fe_frames(struct pt_fe *f) { return __atomic_load_n(&f->frames, __ATOMIC_RELAXED); }
const char *pt_fe_core_name(struct pt_fe *f) { return f->corename; }

int pt_fe_next_message(struct pt_fe *f, char *out, size_t cap)
{
  int got = 0;
  if (!f || !out || !cap) return 0;
  pthread_mutex_lock(&f->mmu);
  if (f->mhead != f->mtail) {
    snprintf(out, cap, "%s", f->msgs[f->mhead]);
    f->mhead = (f->mhead + 1) & 7u;
    got = 1;
  }
  pthread_mutex_unlock(&f->mmu);
  return got;
}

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
