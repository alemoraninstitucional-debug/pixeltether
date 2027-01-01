/* PixelTether: where a core finds the link (socket first, files second) and
 * the always-on core log.
 *
 * Identical copies live in the gpSP and Gambatte trees (header only, C99 and
 * C++ compatible, Linux). Include it from ONE translation unit per core.
 *
 * Link source, in this order:
 *  1. linkd's Unix socket: <dir>/link.sock, then (default dir only) the
 *     abstract name "@pixeltether-link". linkd checks SO_PEERCRED (root, its
 *     own uid or the player) and replies with one JSON object: state, reason
 *     (linked / not_linked / link_lost), local/peer address, transport,
 *     optional phone-room host fields (peer_kind / server_port) and,
 *     while connected, session_id / session_key. Works whatever uid owns the
 *     files (dArkOS: app as root through sudo, RetroArch as the player).
 *  2. the files <dir>/status.json (0644) + <dir>/session.json (0600).
 *     session.json is trusted when it is a regular file with no group/other
 *     permission bits, its directory is not world-writable, and it is owned
 *     by our euid, by root, or (when the core runs as root) by any uid.
 * <dir> is the directory of $PIXELTETHER_STATUS, else /tmp/pixeltether, then
 * /run/pixeltether.
 *
 * pt_li_get() returns one of PT_LI_* and fills a flat text document in which
 * the "key": value pairs of the reply (or of status.json then session.json)
 * can be looked up; session keys are only present when trusted.
 *
 * Logs are off until the player turns them on (PT_LI_LOGS_KEY, pt_li_set_logs():
 * the core option, or PIXELTETHER_LOGS in the environment, for tests): nothing
 * below is written then. The libretro log callback still gets every line.
 *
 * Core log: <dir>/core-<name>.log (only when <dir> exists; never created
 * here), capped at PT_LI_LOG_CAP bytes and rotated once to .log.1, plus an
 * optional hook (the libretro log callback). Never logs a key.
 * Second copy next to the game, on the SD card the user can always reach
 * (ArkOS/dArkOS hide /tmp and RetroArch's folders): pt_li_set_rom() makes
 * <rom dir>/pixeltether-logs/ and truncates core-<name>.log there at content
 * load; capped at PT_LI_ROMLOG_CAP. Silently off when the ROM folder is not
 * writable. Nothing else is ever written there (divergence dumps go to
 * pixeltether-logs/divergence/, see pt_li_rom_dir()); ROM files are never touched.
 */
#ifndef PT_LINKINFO_H
#define PT_LINKINFO_H

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/un.h>

#ifndef O_NOFOLLOW
#define O_NOFOLLOW 0
#endif
#ifndef O_CLOEXEC
#define O_CLOEXEC 0
#endif

enum { PT_LI_LINKED = 0, PT_LI_NOT_LINKED, PT_LI_LOST, PT_LI_NO_SERVICE, PT_LI_UNTRUSTED };

#define PT_LI_DOC 8192
#define PT_LI_LOG_CAP 65536
#define PT_LI_ROMLOG_CAP (512 * 1024)
#define PT_LI_CACHE_MS 500
#define PT_LI_ABSTRACT "pixeltether-link"

typedef void (*pt_li_hook_fn)(const char *line);

static char pt_li_name[24] = "core";
static pt_li_hook_fn pt_li_hook = NULL;
static pthread_mutex_t pt_li_lock = PTHREAD_MUTEX_INITIALIZER;
static char pt_li_romdir[1024];   /* <rom dir>/pixeltether-logs, "" = off */
static char pt_li_rompath[1024];
static int pt_li_logs;            /* the core option */

#define PT_LI_LOGS_KEY "pixeltether_logs"
#define PT_LI_LOGS_DESC "PixelTether: Write Logs"
#define PT_LI_LOGS_INFO "Writes what the link does to a 'pixeltether-logs' folder next to the game. Turn it on to report a problem; off, nothing is written."

static inline int pt_li_logs_on(void)
{
  return pt_li_logs || getenv("PIXELTETHER_LOGS") != NULL;
}

static inline const char *pt_li_reason_name(int r)
{
  switch (r) {
  case PT_LI_LINKED: return "linked";
  case PT_LI_NOT_LINKED: return "not linked in the app";
  case PT_LI_LOST: return "link lost";
  case PT_LI_NO_SERVICE: return "PixelTether service not running";
  default: return "session not readable";
  }
}

static inline long long pt_li_now_ms(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (long long)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

/* Directory candidates: the directory of $PIXELTETHER_STATUS only, or the
 * two defaults. Returns the count. */
static inline unsigned pt_li_dirs(char dirs[2][1024])
{
  const char *st = getenv("PIXELTETHER_STATUS");
  if (st && *st) {
    const char *sl = strrchr(st, '/');
    if (sl == st)
      snprintf(dirs[0], 1024, "/");
    else if (sl)
      snprintf(dirs[0], 1024, "%.*s", (int)(sl - st), st);
    else
      snprintf(dirs[0], 1024, ".");
    return 1;
  }
  snprintf(dirs[0], 1024, "/tmp/pixeltether");
  snprintf(dirs[1], 1024, "/run/pixeltether");
  return 2;
}

/* ---- core log ---------------------------------------------------------- */

static inline void pt_li_open_rom_log(void)
{
  const char *rom_path = pt_li_rompath;
  char dir[1024], path[1100];
  const char *sl;
  struct stat s;
  int fd;
  pt_li_romdir[0] = 0;
  if (!pt_li_logs_on() || !(sl = strrchr(rom_path, '/')) || sl == rom_path)
    return;
  if (snprintf(dir, sizeof(dir), "%.*s/pixeltether-logs", (int)(sl - rom_path), rom_path) >= (int)sizeof(dir))
    return;
  if (mkdir(dir, 0755) && errno != EEXIST)
    return;
  if (lstat(dir, &s) || !S_ISDIR(s.st_mode))
    return;
  snprintf(path, sizeof(path), "%.1024s/core-%.20s.log", dir, pt_li_name);
  fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0644);
  if (fd < 0)
    return;
  close(fd);
  snprintf(pt_li_romdir, sizeof(pt_li_romdir), "%s", dir);
}

/* Call at content load (after pt_li_name is set). */
static inline void pt_li_set_rom(const char *rom_path)
{
  snprintf(pt_li_rompath, sizeof(pt_li_rompath), "%s", rom_path ? rom_path : "");
  pt_li_open_rom_log();
}

/* What the core option says, at any time. */
static inline void pt_li_set_logs(int on)
{
  if (on == pt_li_logs)
    return;
  pt_li_logs = on;
  pt_li_open_rom_log();
}

/* <rom dir>/pixeltether-logs/<sub> (created), or 0 when the ROM folder is not writable. */
static inline int pt_li_rom_dir(const char *sub, char *out, size_t len)
{
  struct stat s;
  if (!pt_li_romdir[0])
    return 0;
  if (snprintf(out, len, "%s/%s", pt_li_romdir, sub) >= (int)len)
    return 0;
  if (mkdir(out, 0755) && errno != EEXIST)
    return 0;
  return !lstat(out, &s) && S_ISDIR(s.st_mode);
}

static inline void pt_li_rom_line(const char *buf, int k)
{
  char path[1100];
  struct stat s;
  int fd;
  if (!pt_li_romdir[0])
    return;
  snprintf(path, sizeof(path), "%.1024s/core-%.20s.log", pt_li_romdir, pt_li_name);
  fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0644);
  if (fd < 0)
    return;
  if (!fstat(fd, &s) && S_ISREG(s.st_mode)) {
    if (s.st_size > PT_LI_ROMLOG_CAP && !ftruncate(fd, 0)) {
      static const char m[] = "(log restarted: 512 KB cap)\n";
      if (write(fd, m, sizeof(m) - 1) < 0) {
        /* best effort */
      }
    }
    if (write(fd, buf, (size_t)k) < 0) {
      /* best effort */
    }
  }
  close(fd);
}

static inline void pt_li_file_line(const char *line)
{
  static long long win_start;
  static unsigned win_lines;
  char dirs[2][1024], path[1100], old[1110], buf[768];
  struct stat s;
  long long now = pt_li_now_ms();
  int fd, k;
  if (!pt_li_logs_on())
    return;
  /* rate limit: 60 lines per 10 s window (a flood of identical events
   * must not turn into disk I/O every frame) */
  if (now - win_start > 10000) {
    win_start = now;
    win_lines = 0;
  }
  if (++win_lines > 60) {
    if (win_lines != 61)
      return;
    line = "(more lines in this 10 s window suppressed)";
  }
  {
    time_t t = time(NULL);
    struct tm tm;
    localtime_r(&t, &tm);
    k = snprintf(buf, sizeof(buf), "%04d-%02d-%02d %02d:%02d:%02d [pid %d euid %u] %s\n",
                 tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday, tm.tm_hour, tm.tm_min, tm.tm_sec,
                 (int)getpid(), (unsigned)geteuid(), line);
  }
  if (k > (int)sizeof(buf) - 1)
    k = (int)sizeof(buf) - 1;
  if (k <= 0)
    return;
  pt_li_rom_line(buf, k);
  pt_li_dirs(dirs);
  snprintf(path, sizeof(path), "%.1024s/core-%.20s.log", dirs[0], pt_li_name);
  fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0644);
  if (fd < 0)
    return;
  if (fstat(fd, &s) || !S_ISREG(s.st_mode)) {
    close(fd);
    return;
  }
  if (s.st_size > PT_LI_LOG_CAP) {
    close(fd);
    snprintf(old, sizeof(old), "%s.1", path);
    rename(path, old);
    fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0644);
    if (fd < 0)
      return;
  }
  if (write(fd, buf, (size_t)k) < 0) {
    /* nothing to do: logging is best effort */
  }
  close(fd);
}

/* File only (the caller already logged through the frontend). */
static inline void pt_li_filef(const char *fmt, ...)
{
  char line[640];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(line, sizeof(line), fmt, ap);
  va_end(ap);
  pt_li_file_line(line);
}

/* File + hook (libretro log) + stderr with PIXELTETHER_DEBUG. */
static inline void pt_li_logf(const char *fmt, ...)
{
  char line[640];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(line, sizeof(line), fmt, ap);
  va_end(ap);
  pt_li_file_line(line);
  if (pt_li_hook)
    pt_li_hook(line);
  if (getenv("PIXELTETHER_DEBUG"))
    fprintf(stderr, "[pt-%s] %s\n", pt_li_name, line);
}

/* ---- document lookups -------------------------------------------------- */

/* "key": value from a flat JSON-ish text (first occurrence). */
static inline int pt_li_value(const char *doc, const char *key, char *out, size_t len)
{
  char pat[96];
  const char *p;
  size_t k = 0;
  if (!len)
    return 0;
  out[0] = 0;
  snprintf(pat, sizeof(pat), "\"%s\"", key);
  p = strstr(doc, pat);
  if (!p)
    return 0;
  p += strlen(pat);
  while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n')
    p++;
  if (*p != ':')
    return 0;
  p++;
  while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n')
    p++;
  if (*p == '"') {
    p++;
    while (*p && *p != '"' && k + 1 < len)
      out[k++] = *p++;
  } else {
    while (*p && *p != ',' && *p != '}' && *p != ' ' && *p != '\n' && *p != '\r' && k + 1 < len)
      out[k++] = *p++;
    if (k == 4 && !strncmp(out, "null", 4))
      k = 0;
  }
  out[k] = 0;
  return k > 0;
}

/* Phone-room host fields added by the app ("peer_kind", "server_port"). */
struct pt_li_phone_info {
  char peer_ip[64];
  char peer_kind[32];
  char session_id[32];
  char session_key[80];
  char device_name[32];
  int server_port;
};

static inline int pt_li_peer_kind(const char *doc, char *out, size_t len)
{
  return pt_li_value(doc, "peer_kind", out, len);
}

static inline int pt_li_server_port(const char *doc)
{
  char buf[16];
  int p;
  if (!pt_li_value(doc, "server_port", buf, sizeof(buf)))
    return 0;
  p = atoi(buf);
  return (p > 0 && p <= 65535) ? p : 0;
}

static inline int pt_li_phone_extract(const char *doc, struct pt_li_phone_info *out)
{
  memset(out, 0, sizeof(*out));
  pt_li_value(doc, "peer_ip", out->peer_ip, sizeof(out->peer_ip));
  pt_li_peer_kind(doc, out->peer_kind, sizeof(out->peer_kind));
  pt_li_value(doc, "session_id", out->session_id, sizeof(out->session_id));
  pt_li_value(doc, "session_key", out->session_key, sizeof(out->session_key));
  if (!pt_li_value(doc, "local_name", out->device_name, sizeof(out->device_name)) &&
      !pt_li_value(doc, "device_name", out->device_name, sizeof(out->device_name)))
    pt_li_value(doc, "console_name", out->device_name, sizeof(out->device_name));
  out->server_port = pt_li_server_port(doc);
  if (!out->server_port)
    out->server_port = 47775;
  return out->peer_kind[0] != 0;
}

static inline void pt_li_cat(char *why, size_t wlen, const char *fmt, ...)
{
  size_t n = strlen(why);
  va_list ap;
  if (n + 3 >= wlen)
    return;
  if (n) {
    why[n++] = ';';
    why[n++] = ' ';
    why[n] = 0;
  }
  va_start(ap, fmt);
  vsnprintf(why + n, wlen - n, fmt, ap);
  va_end(ap);
}

/* ---- 1. linkd socket ----------------------------------------------------- */

/* 1 reply in doc, 0 nobody listening, -1 refused / bad reply. */
static inline int pt_li_socket(char *doc, size_t len, char *why, size_t wlen)
{
  char dirs[2][1024], paths[2][1100];
  unsigned nd = pt_li_dirs(dirs), i, np = nd;
  int abstract = !(getenv("PIXELTETHER_STATUS") && *getenv("PIXELTETHER_STATUS"));
  for (i = 0; i < nd; i++)
    snprintf(paths[i], sizeof(paths[i]), "%.1024s/link.sock", dirs[i]);
  for (i = 0; i < np + (unsigned)abstract; i++) {
    struct sockaddr_un a;
    socklen_t alen;
    struct timeval tv = { 0, 400000 };
    const char *label = i < np ? paths[i] : "@" PT_LI_ABSTRACT;
    size_t n = 0;
    int fd;
    memset(&a, 0, sizeof(a));
    a.sun_family = AF_UNIX;
    if (i < np) {
      struct stat s;
      if (strlen(paths[i]) >= sizeof(a.sun_path))
        continue;
      if (stat(paths[i], &s)) {
        pt_li_cat(why, wlen, "%s: %s", label, strerror(errno));
        continue;
      }
      memcpy(a.sun_path, paths[i], strlen(paths[i]) + 1);
      alen = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + strlen(paths[i]) + 1);
    } else {
      memcpy(a.sun_path + 1, PT_LI_ABSTRACT, sizeof(PT_LI_ABSTRACT) - 1);
      alen = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + sizeof(PT_LI_ABSTRACT) - 1);
    }
    fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) {
      pt_li_cat(why, wlen, "socket: %s", strerror(errno));
      return 0;
    }
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    if (connect(fd, (struct sockaddr *)&a, alen)) {
      pt_li_cat(why, wlen, "%s: %s", label, strerror(errno));
      close(fd);
      continue;
    }
    if (send(fd, "GET\n", 4, MSG_NOSIGNAL) != 4) {
      pt_li_cat(why, wlen, "%s: send: %s", label, strerror(errno));
      close(fd);
      continue;
    }
    while (n + 1 < len) {
      ssize_t r = recv(fd, doc + n, len - 1 - n, 0);
      if (r < 0 && errno == EINTR)
        continue;
      if (r <= 0)
        break;
      n += (size_t)r;
    }
    close(fd);
    doc[n] = 0;
    if (!n || doc[0] != '{') {
      pt_li_cat(why, wlen, "%s: empty reply", label);
      doc[0] = 0;
      continue;
    }
    {
      char err[32];
      if (pt_li_value(doc, "error", err, sizeof(err))) {
        pt_li_cat(why, wlen, "%s: refused (%s, our euid %u is not root / the player)", label, err,
                  (unsigned)geteuid());
        doc[0] = 0;
        return -1;
      }
    }
    pt_li_cat(why, wlen, "%s: answered", label);
    return 1;
  }
  return 0;
}

/* ---- 2. files ------------------------------------------------------------ */

/* Read a whole small file through an fd (no symlink following). */
static inline ssize_t pt_li_read_fd(int fd, char *out, size_t len)
{
  size_t n = 0;
  while (n + 1 < len) {
    ssize_t r = read(fd, out + n, len - 1 - n);
    if (r < 0 && errno == EINTR)
      continue;
    if (r <= 0)
      break;
    n += (size_t)r;
  }
  out[n] = 0;
  return (ssize_t)n;
}

/* session.json trust rule; 1 trusted (fd kept open in *fdp), 0 rejected. */
static inline int pt_li_session_trusted(const char *dir, const char *path, int *fdp, char *why, size_t wlen)
{
  struct stat s, d;
  uid_t me = geteuid();
  int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
  *fdp = -1;
  if (fd < 0) {
    int e = errno;
    if (!lstat(path, &s))
      pt_li_cat(why, wlen, "%s uid %u mode %04o: cannot open (%s; core euid %u)", path, (unsigned)s.st_uid,
                (unsigned)(s.st_mode & 07777), strerror(e), (unsigned)me);
    else
      pt_li_cat(why, wlen, "%s: %s", path, strerror(e));
    return 0;
  }
  if (fstat(fd, &s) || !S_ISREG(s.st_mode)) {
    pt_li_cat(why, wlen, "%s: not a regular file", path);
    close(fd);
    return 0;
  }
  if (s.st_mode & 077) {
    pt_li_cat(why, wlen, "%s uid %u mode %04o: rejected, readable by others (must be 0600)", path,
              (unsigned)s.st_uid, (unsigned)(s.st_mode & 07777));
    close(fd);
    return 0;
  }
  if (s.st_uid != me && s.st_uid != 0 && me != 0) {
    pt_li_cat(why, wlen, "%s uid %u mode %04o: rejected, owner is neither us (euid %u) nor root", path,
              (unsigned)s.st_uid, (unsigned)(s.st_mode & 07777), (unsigned)me);
    close(fd);
    return 0;
  }
  if (stat(dir, &d) || (d.st_mode & S_IWOTH)) {
    pt_li_cat(why, wlen, "%s: rejected, directory %s is world-writable or missing", path, dir);
    close(fd);
    return 0;
  }
  pt_li_cat(why, wlen, "%s uid %u mode %04o: trusted (core euid %u)", path, (unsigned)s.st_uid,
            (unsigned)(s.st_mode & 07777), (unsigned)me);
  *fdp = fd;
  return 1;
}

static inline int pt_li_files(char *doc, size_t len, char *why, size_t wlen, int sock_state)
{
  char dirs[2][1024], path[1100], state[24];
  unsigned nd = pt_li_dirs(dirs), i;
  for (i = 0; i < nd; i++) {
    struct stat s, ss;
    ssize_t n = 0;
    int fd, have_status = 0, have_session;
    doc[0] = 0;
    state[0] = 0;
    snprintf(path, sizeof(path), "%.1024s/status.json", dirs[i]);
    fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
      pt_li_cat(why, wlen, "%s: %s", path, strerror(errno));
    else if (fstat(fd, &s) || !S_ISREG(s.st_mode))
      pt_li_cat(why, wlen, "%s: not a regular file", path);
    else {
      n = pt_li_read_fd(fd, doc, len / 2);
      have_status = 1;
      pt_li_value(doc, "state", state, sizeof(state));
      pt_li_cat(why, wlen, "%s uid %u mode %04o: state %s", path, (unsigned)s.st_uid,
                (unsigned)(s.st_mode & 07777), state[0] ? state : "?");
    }
    if (fd >= 0)
      close(fd);
    snprintf(path, sizeof(path), "%.1024s/session.json", dirs[i]);
    have_session = !lstat(path, &ss);
    if (!have_status && !have_session)
      continue;
    if (have_status && strcmp(state, "connected")) {
      char msg[40] = "";
      pt_li_value(doc, "message", msg, sizeof(msg));
      if (sock_state == 0)               /* nobody answers on link.sock: no linkd */
        return PT_LI_NO_SERVICE;
      if (!strcmp(state, "error") && (!strcmp(msg, "msg.peer_lost") || !strcmp(msg, "msg.link_down")))
        return PT_LI_LOST;
      return PT_LI_NOT_LINKED;
    }
    if (!have_session) {
      pt_li_cat(why, wlen, "%s: missing", path);
      return PT_LI_NOT_LINKED;
    }
    /* connected (or no status.json at all): the credentials come from session.json */
    if (!pt_li_session_trusted(dirs[i], path, &fd, why, wlen))
      return PT_LI_UNTRUSTED;
    if (n > 0 && (size_t)n + 2 < len) {
      doc[n] = '\n';
      pt_li_read_fd(fd, doc + n + 1, len - (size_t)n - 1);
    } else if (n == 0)
      pt_li_read_fd(fd, doc, len);
    close(fd);
    {
      char k[8];
      if (!pt_li_value(doc, "session_key", k, sizeof(k))) {
        pt_li_cat(why, wlen, "%s: no session_key", path);
        return PT_LI_UNTRUSTED;
      }
    }
    return PT_LI_LINKED;
  }
  doc[0] = 0;
  return sock_state == 0 ? PT_LI_NO_SERVICE : PT_LI_NOT_LINKED;
}

/* ---- the one entry point ------------------------------------------------- */

static char pt_li_cache[PT_LI_DOC];
static int pt_li_cache_r = PT_LI_NO_SERVICE;
static long long pt_li_cache_at = -1000000;
static char pt_li_last_log[1400];

/* Fills doc (PT_LI_DOC bytes is enough) and returns PT_LI_*. Cached for
 * PT_LI_CACHE_MS; logs the source and the reason whenever they change. */
static inline int pt_li_get(char *doc, size_t len)
{
  int r;
  pthread_mutex_lock(&pt_li_lock);
  if (pt_li_now_ms() - pt_li_cache_at >= PT_LI_CACHE_MS) {
    char why[1200] = "", state[24] = "", reason[24] = "", line[1400];
    int s = pt_li_socket(pt_li_cache, sizeof(pt_li_cache), why, sizeof(why));
    if (s == 1) {
      pt_li_value(pt_li_cache, "state", state, sizeof(state));
      pt_li_value(pt_li_cache, "reason", reason, sizeof(reason));
      if (!strcmp(state, "connected")) {
        char k[8];
        r = pt_li_value(pt_li_cache, "session_key", k, sizeof(k)) ? PT_LI_LINKED : PT_LI_NOT_LINKED;
      } else
        r = !strcmp(reason, "link_lost") ? PT_LI_LOST : PT_LI_NOT_LINKED;
    } else
      r = pt_li_files(pt_li_cache, sizeof(pt_li_cache), why, sizeof(why), s);
    pt_li_cache_r = r;
    pt_li_cache_at = pt_li_now_ms();
    snprintf(line, sizeof(line), "link source: %s via %s [%s]", pt_li_reason_name(r),
             s == 1 ? "link.sock" : "files", why);
    if (strcmp(line, pt_li_last_log)) {
      snprintf(pt_li_last_log, sizeof(pt_li_last_log), "%s", line);
      pthread_mutex_unlock(&pt_li_lock);
      pt_li_logf("%s", line);
      pthread_mutex_lock(&pt_li_lock);
    }
  }
  r = pt_li_cache_r;
  if (len) {
    snprintf(doc, len, "%s", pt_li_cache);
  }
  pthread_mutex_unlock(&pt_li_lock);
  return r;
}

/* Forget the cached answer (a new search starts from a fresh read). */
static inline void pt_li_invalidate(void)
{
  pthread_mutex_lock(&pt_li_lock);
  pt_li_cache_at = -1000000;
  pthread_mutex_unlock(&pt_li_lock);
}

/* Last reason without a new read. */
static inline int pt_li_last(void)
{
  int r;
  pthread_mutex_lock(&pt_li_lock);
  r = pt_li_cache_r;
  pthread_mutex_unlock(&pt_li_lock);
  return r;
}

#endif
