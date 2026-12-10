/* core_name.c: library_name selection + save continuity of the gpSP / Gambatte cores (PC test).
 * usage: core_name <gpsp|gambatte> <built core .so> <rom> <workdir>
 * (a) the core copied to <core>_pixeltether_libretro.so reports "<Stock> PixelTether", copied to
 *     <core>_libretro.so reports "<Stock>" (both loaded in one process).
 * (b) save copy: environment gives <workdir>/saves/<Stock> PixelTether, sibling <workdir>/saves/<Stock>/<rom>.srm. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdarg.h>
#include <stdbool.h>
#include <dlfcn.h>
#include <unistd.h>
#include <sys/stat.h>
#include <libretro.h>

static int failed;
#define CHECK(c, ...) do { if (!(c)) { failed++; printf("FAIL line %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static char g_savedir[4096];
static char g_log[8192];

static void logf_cb(enum retro_log_level lvl, const char *fmt, ...)
{
   char b[2048]; va_list ap; (void)lvl;
   va_start(ap, fmt); vsnprintf(b, sizeof b, fmt, ap); va_end(ap);
   if (strlen(g_log) + strlen(b) < sizeof g_log - 1) strcat(g_log, b);
}
static bool env_cb(unsigned cmd, void *data)
{
   switch (cmd)
   {
      case RETRO_ENVIRONMENT_GET_LOG_INTERFACE: ((struct retro_log_callback *)data)->log = logf_cb; return true;
      case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY: *(const char **)data = g_savedir[0] ? g_savedir : NULL; return g_savedir[0] != 0;
      case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY: *(const char **)data = "/nonexistent"; return true;
      case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: return true;
      case RETRO_ENVIRONMENT_GET_CAN_DUPE: *(bool *)data = true; return true;
      default: return false;
   }
}
static void vid_cb(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void as_cb(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t asb_cb(const int16_t *d, size_t n) { (void)d; return n; }
static void ip_cb(void) {}
static int16_t is_cb(unsigned a, unsigned b, unsigned c, unsigned d) { (void)a; (void)b; (void)c; (void)d; return 0; }

static int sh(const char *fmt, ...)
{
   char b[8192]; va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof b, fmt, ap); va_end(ap);
   return system(b);
}
static long fsize(const char *p) { struct stat st; return stat(p, &st) ? -1 : (long)st.st_size; }
static int same(const char *a, const char *b) { return sh("cmp -s '%s' '%s'", a, b) == 0; }

static void *open_core(const char *src, const char *dir, const char *name)
{
   char dst[4096];
   sh("mkdir -p '%s'", dir);
   snprintf(dst, sizeof dst, "%s/%s", dir, name);
   if (sh("cp '%s' '%s'", src, dst)) { printf("cp failed\n"); exit(2); }
   void *h = dlopen(dst, RTLD_NOW | RTLD_LOCAL);
   if (!h) { printf("dlopen %s: %s\n", dst, dlerror()); exit(2); }
   return h;
}
static const char *core_name(void *h)
{
   void (*gsi)(struct retro_system_info *) = (void (*)(struct retro_system_info *))dlsym(h, "retro_get_system_info");
   static struct retro_system_info si;
   memset(&si, 0, sizeof si);
   gsi(&si);
   return si.library_name;
}

/* returns 1 when the game load got to run; fills the log */
static void load(void *h, int gambatte, const char *rom, const char *savedir)
{
   void (*sset)(retro_environment_t) = dlsym(h, "retro_set_environment");
   void (*svid)(retro_video_refresh_t) = dlsym(h, "retro_set_video_refresh");
   void (*sas)(retro_audio_sample_t) = dlsym(h, "retro_set_audio_sample");
   void (*sasb)(retro_audio_sample_batch_t) = dlsym(h, "retro_set_audio_sample_batch");
   void (*sip)(retro_input_poll_t) = dlsym(h, "retro_set_input_poll");
   void (*sis)(retro_input_state_t) = dlsym(h, "retro_set_input_state");
   void (*init)(void) = dlsym(h, "retro_init");
   bool (*lg)(const struct retro_game_info *) = dlsym(h, "retro_load_game");
   struct retro_game_info gi; static unsigned char gb[0x8000];
   snprintf(g_savedir, sizeof g_savedir, "%s", savedir);
   g_log[0] = 0;
   sset(env_cb); svid(vid_cb); sas(as_cb); sasb(asb_cb); sip(ip_cb); sis(is_cb);
   init();
   memset(&gi, 0, sizeof gi);
   gi.path = rom;
   if (gambatte) { memset(gb, 0, sizeof gb); gi.data = gb; gi.size = sizeof gb; }
   (void)lg(&gi);
}

int main(int argc, char **argv)
{
   if (argc < 5) { printf("usage: core_name <gpsp|gambatte> <core.so> <rom> <workdir>\n"); return 2; }
   int gb = !strcmp(argv[1], "gambatte");
   const char *so = argv[2], *rom = argv[3], *w = argv[4];
   const char *stock = gb ? "Gambatte" : "gpSP", *own = gb ? "Gambatte PixelTether" : "gpSP PixelTether";
   const char *pre = gb ? "gambatte" : "gpsp";
   char d[4096], fn[256], rb[256], p[4096], q[4096], old[4096], nw[4096], nwdir[4096], olddir[4096];
   const char *e;

   sh("rm -rf '%s'", w);
   /* (a) names */
   snprintf(fn, sizeof fn, "%s_pixeltether_libretro.so", pre); snprintf(d, sizeof d, "%s/own", w);
   void *h_own = open_core(so, d, fn);
   snprintf(fn, sizeof fn, "%s_libretro.so", pre); snprintf(d, sizeof d, "%s/stock", w);
   void *h_stock = open_core(so, d, fn);
   const char *n1 = core_name(h_own), *n2 = core_name(h_stock);
   printf("own file   -> \"%s\"\nstock file -> \"%s\"\n", n1, n2);
   CHECK(n1 && !strcmp(n1, own), "own file name %s", n1);
   CHECK(n2 && !strcmp(n2, stock), "stock file name %s", n2);
   CHECK(strcmp(own, "gpSP") && strcmp(own, "Gambatte"), "collision");

   /* ROM basename */
   e = strrchr(rom, '/'); e = e ? e + 1 : rom; snprintf(rb, sizeof rb, "%s", e);
   char *dot = strrchr(rb, '.'); if (dot) *dot = 0;
   snprintf(nwdir, sizeof nwdir, "%s/saves/%s", w, own);
   snprintf(olddir, sizeof olddir, "%s/saves/%s", w, stock);
   snprintf(nw, sizeof nw, "%s/%s.srm", nwdir, rb); snprintf(old, sizeof old, "%s/%s.srm", olddir, rb);
   sh("mkdir -p '%s' && head -c 32768 /dev/urandom > '%s' && chmod 640 '%s'", olddir, old, old);

   /* (b1) copy happens: new dir does not exist yet, own file name */
   snprintf(d, sizeof d, "%s/c1", w); snprintf(fn, sizeof fn, "%s_pixeltether_libretro.so", pre);
   load(open_core(so, d, fn), gb, rom, nwdir);
   CHECK(fsize(nw) == 32768 && same(old, nw), "save not copied");
   CHECK(fsize(old) == 32768, "old file touched");
   { struct stat a, b; CHECK(!stat(old, &a) && !stat(nw, &b) && (a.st_mode & 07777) == (b.st_mode & 07777), "mode differs"); }
   CHECK(strstr(g_log, "save copied"), "no log line (log: %s)", g_log);
   CHECK(sh("ls '%s'/.pt_copy_* >/dev/null 2>&1", nwdir) != 0, "temp file left");
   /* trailing slash on the dir is accepted: second run, new file exists -> untouched */
   sh("echo mine > '%s'", nw);
   snprintf(d, sizeof d, "%s/c2", w);
   snprintf(p, sizeof p, "%s/", nwdir);
   load(open_core(so, d, fn), gb, rom, p);
   CHECK(fsize(nw) == 5, "existing new file overwritten (size %ld)", fsize(nw));
   CHECK(!strstr(g_log, "save copied"), "logged a copy although the file existed");
   /* (b2) other rom: nothing in old -> nothing created */
   sh("rm -f '%s'", nw);
   snprintf(d, sizeof d, "%s/c3", w);
   snprintf(q, sizeof q, "%s/other_game.gba", w);
   load(open_core(so, d, fn), gb, q, nwdir);
   { char o[4096]; snprintf(o, sizeof o, "%s/other_game.srm", nwdir); CHECK(fsize(o) < 0, "created a file from nothing"); }
   /* (b3) stock file name: never copies, even with the new-name folder */
   snprintf(d, sizeof d, "%s/c4", w); snprintf(fn, sizeof fn, "%s_libretro.so", pre);
   load(open_core(so, d, fn), gb, rom, nwdir);
   CHECK(fsize(nw) < 0, "stock-named core copied the save");
   /* (b4) save dir not named after the library: nothing */
   snprintf(d, sizeof d, "%s/c5", w); snprintf(fn, sizeof fn, "%s_pixeltether_libretro.so", pre);
   snprintf(p, sizeof p, "%s/saves", w);
   load(open_core(so, d, fn), gb, rom, p);
   CHECK(fsize(nw) < 0, "copied with a plain save dir");
   /* old stays intact */
   CHECK(fsize(old) == 32768, "old file lost");
   printf("RESULT corename_%s=%s\n", pre, failed ? "FAIL" : "PASS");
   return failed ? 1 : 0;
}
