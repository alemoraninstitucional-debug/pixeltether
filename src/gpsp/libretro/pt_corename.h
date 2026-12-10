/* pt_corename.h - library_name selection and save continuity (identical copy in the gpSP and Gambatte trees).
 *
 * The cores report the stock library_name only when they run as a REPLACED stock file
 * (gpsp_libretro.so / gambatte_libretro.so); from their own PixelTether file
 * (<core>_pixeltether_libretro.so) they report "<Stock> PixelTether", so RetroArch keeps separate
 * options / overrides / remaps / per-core save and state folders.  When the saves are sorted by core
 * (<savedir>/<library_name>/) the game's .srm is COPIED once from the stock-named folder
 * (never moved, never overwritten).  Plain C, valid in C and C++. */
#ifndef PT_CORENAME_H
#define PT_CORENAME_H

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/stat.h>
#if defined(__linux__) || defined(__ANDROID__)
#include <dlfcn.h>
#define PT_CORENAME_HAVE_DLADDR 1
#endif

/* addr: any function of this core. Returns own_name when the loaded file name contains
 * "_pixeltether_libretro", else stock_name (also when dladdr is unavailable or fails). Cached. */
static const char *pt_corename_resolve(const char *stock_name, const char *own_name, void *addr)
{
   static const char *cached = NULL;
   if (cached)
      return cached;
   cached = stock_name;
#ifdef PT_CORENAME_HAVE_DLADDR
   {
      Dl_info di;
      memset(&di, 0, sizeof(di));
      if (addr && dladdr(addr, &di) && di.dli_fname)
      {
         const char *b = strrchr(di.dli_fname, '/');
         b = b ? b + 1 : di.dli_fname;
         if (strstr(b, "_pixeltether_libretro"))
            cached = own_name;
      }
   }
#else
   (void)own_name; (void)addr;
#endif
   return cached;
}

#define PT_CN_PATH 4096

static int pt_corename_copy_file(const char *src, const char *newdir, const char *dst)
{
   int in, out, rc = -1;
   struct stat st;
   char tmp[PT_CN_PATH + 32];
   char buf[16384];
   ssize_t n;

   in = open(src, O_RDONLY);
   if (in < 0)
      return -1;
   if (fstat(in, &st) != 0 || !S_ISREG(st.st_mode))
   {
      close(in);
      return -1;
   }
   mkdir(newdir, 0755); /* EEXIST is fine */
   snprintf(tmp, sizeof(tmp), "%s/.pt_copy_XXXXXX", newdir);
   out = mkstemp(tmp);
   if (out < 0)
   {
      close(in);
      return -1;
   }
   rc = 0;
   while ((n = read(in, buf, sizeof(buf))) > 0)
   {
      const char *p = buf;
      while (n > 0)
      {
         ssize_t w = write(out, p, (size_t)n);
         if (w <= 0) { rc = -1; break; }
         p += w; n -= w;
      }
      if (rc)
         break;
   }
   if (n < 0)
      rc = -1;
   if (rc == 0 && (fsync(out) != 0 || fchmod(out, st.st_mode & 07777) != 0))
      rc = -1;
   close(in);
   if (close(out) != 0)
      rc = -1;
   if (rc == 0)
   {
      /* link() never replaces an existing file; fall back to check + rename where links are unsupported */
      if (link(tmp, dst) == 0)
         unlink(tmp);
      else if (errno == EEXIST)
      {
         unlink(tmp);
         rc = 1; /* somebody created it meanwhile: leave it */
      }
      else if (access(dst, F_OK) != 0 && rename(tmp, dst) == 0)
         ;
      else
      {
         unlink(tmp);
         rc = -1;
      }
   }
   else
      unlink(tmp);
   return rc;
}

/* Copies <rom basename>.srm from <savedir>/../<old_name>/ to <savedir> when savedir's last component is
 * new_name and the new file does not exist. Returns 1 when a file was copied, else 0.
 * logf (optional) gets one line. */
static int pt_corename_save_continuity(const char *savedir, const char *new_name, const char *old_name,
                                       const char *rompath, void (*logf)(const char *))
{
   char dir[PT_CN_PATH], olddir[PT_CN_PATH], base[PT_CN_PATH], src[PT_CN_PATH + 16], dst[PT_CN_PATH + 16];
   char msg[2 * PT_CN_PATH + 64];
   const char *comp, *r, *e;
   size_t len, nl;
   char *slash;
   struct stat st;

   if (!savedir || !savedir[0] || !rompath || !new_name || !old_name || strcmp(new_name, old_name) == 0)
      return 0;
   len = strlen(savedir);
   if (len >= sizeof(dir))
      return 0;
   memcpy(dir, savedir, len + 1);
   while (len > 1 && dir[len - 1] == '/')
      dir[--len] = 0;
   slash = strrchr(dir, '/');
   comp = slash ? slash + 1 : dir;
   if (strcmp(comp, new_name) != 0)
      return 0;
   if (slash)
   {
      *slash = 0;
      if (snprintf(olddir, sizeof(olddir), "%s/%s", slash == dir ? "" : dir, old_name) >= (int)sizeof(olddir))
         return 0;
      *slash = '/';
   }
   else if (snprintf(olddir, sizeof(olddir), "%s", old_name) >= (int)sizeof(olddir))
      return 0;
   /* rom basename without extension (what the frontend uses for <name>.srm) */
   r = strrchr(rompath, '/');
   if (!r) r = strrchr(rompath, '\\');
   r = r ? r + 1 : rompath;
   e = strrchr(r, '.');
   nl = e && e != r ? (size_t)(e - r) : strlen(r);
   if (nl == 0 || nl >= sizeof(base))
      return 0;
   memcpy(base, r, nl);
   base[nl] = 0;
   if (snprintf(dst, sizeof(dst), "%s/%s.srm", dir, base) >= (int)sizeof(dst) ||
       snprintf(src, sizeof(src), "%s/%s.srm", olddir, base) >= (int)sizeof(src))
      return 0;
   if (lstat(dst, &st) == 0)
      return 0; /* never overwrite */
   if (stat(src, &st) != 0 || !S_ISREG(st.st_mode))
      return 0;
   if (pt_corename_copy_file(src, dir, dst) == 0)
   {
      if (logf)
      {
         snprintf(msg, sizeof(msg), "save copied from the stock-named folder: %s -> %s", src, dst);
         logf(msg);
      }
      return 1;
   }
   return 0;
}

#endif
