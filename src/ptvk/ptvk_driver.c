/* ptvk: finds the Vulkan driver of whatever console or phone this runs on. GPL-2.0-or-later.
 *
 * The order: PTVK_DRIVER (a driver or an ICD .json), the system's own driver, ARM's libmali by itself (many
 * RK3326 systems have it with no loader), any other driver registered on the
 * system, malisx2 as SP Kit installs it, and malisx2 as the PixelTether app does.
 * None is trusted by its name: a driver may be there and not work with the kernel, crash or hang. Each one draws a
 * textured triangle in a process of its own, with a time limit, and the picture is read back and checked. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <glob.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <poll.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/syscall.h>
#include "ptvk_driver.h"

#if UINTPTR_MAX > 0xffffffffu
#define BITS 64
#define TRIPLET "aarch64-linux-gnu"
#else
#define BITS 32
#define TRIPLET "arm-linux-gnueabihf"
#endif
#define KIT "/opt/muos/share/emulator/vulkan"
#define PROBE_MS 6000

static void said(void (*log)(const char *), const char *a, const char *b, const char *c)
{
	char t[1400];
	if (!log)
		return;
	snprintf(t, sizeof t, "%s%s%s", a, b, c);
	log(t);
}

/* ---- in this process */
static void *(*direct_gipa)(void *, const char *);
static void *gipa_alone(void *instance, const char *name)
{
	/* a driver by itself need not know this name; the cores ask for it */
	if (!strcmp(name, "vkGetInstanceProcAddr"))
		return (void *)gipa_alone;
	return direct_gipa(instance, name);
}

void *ptvk_open_driver(const struct ptvk_driver *d, void (*log)(const char *))
{
	void *lib, *f;
	if (d->pre[0] && !dlopen(d->pre, RTLD_NOW | RTLD_GLOBAL))
		said(log, "", dlerror(), "");
	if (d->icd[0]) {
		setenv("VK_DRIVER_FILES", d->icd, 1);
		setenv("VK_ICD_FILENAMES", d->icd, 1);
	}
	if (!(lib = dlopen(d->lib, RTLD_NOW | RTLD_LOCAL))) {
		said(log, "", dlerror(), "");
		return NULL;
	}
	if (d->direct) {
		int (*negotiate)(uint32_t *) = (int (*)(uint32_t *))dlsym(lib, "vk_icdNegotiateLoaderICDInterfaceVersion");
		uint32_t v = 5;
		if (negotiate)
			negotiate(&v);
		if (!(f = dlsym(lib, "vk_icdGetInstanceProcAddr")))
			f = dlsym(lib, "vkGetInstanceProcAddr");
		if (!f) {
			said(log, d->lib, ": no Vulkan in it", "");
			return NULL;
		}
		direct_gipa = (void *(*)(void *, const char *))f;
		return (void *)gipa_alone;
	}
	if (!(f = dlsym(lib, "vkGetInstanceProcAddr")))
		said(log, d->lib, ": no vkGetInstanceProcAddr", "");
	return f;
}

/* ---- in a process of its own */
static long now_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000L + t.tv_nsec / 1000000;
}

/* The probe is a program. The app carries it as a file; the cores have it inside, as they are one file each. */
#ifdef PTVK_PROBE_FILE
__asm__(".section .rodata\n.balign 16\nptvk_probe_bytes: .incbin \"" PTVK_PROBE_FILE "\"\nptvk_probe_end:\n.previous\n");
extern const char ptvk_probe_bytes[] __attribute__((visibility("hidden"))), ptvk_probe_end[] __attribute__((visibility("hidden")));
static int probe_file(char *path, size_t n)
{
	static int fd = -1;
	if (fd < 0) {
		size_t len = ptvk_probe_end - ptvk_probe_bytes, at = 0;
		fd = syscall(SYS_memfd_create, "ptvk_probe", 1u /* MFD_CLOEXEC */);
		while (fd >= 0 && at < len) {
			ssize_t k = write(fd, ptvk_probe_bytes + at, len - at);
			if (k <= 0) {
				close(fd);
				fd = -1;
			} else
				at += k;
		}
	}
	snprintf(path, n, "/proc/self/fd/%d", fd);
	return fd >= 0;
}
#endif

static int try_driver(const char *dir, struct ptvk_driver *d, void (*log)(const char *))
{
	char exe[700], out[192] = "", why[64];
	char *const argv[] = { exe, (char *)"--candidate", d->lib, d->icd, d->pre, (char *)(d->direct ? "1" : "0"), NULL };
	int p[2], st = 0, code;
	size_t n = 0;
	long end;
	pid_t pid;

#ifdef PTVK_PROBE_FILE
	(void)dir;
	if (!probe_file(exe, sizeof exe))
		return 0;
#else
	snprintf(exe, sizeof exe, "%s/ptvk_probe", dir);
#endif
	if (pipe2(p, O_CLOEXEC))
		return 0;
	pid = fork();
	if (pid == 0) {
		int nul = open("/dev/null", O_RDWR);
		dup2(nul, 0);
		dup2(p[1], 1);
		dup2(nul, 2);
		execv(exe, argv);
		_exit(126);
	}
	close(p[1]);
	if (pid < 0) {
		close(p[0]);
		return 0;
	}
	end = now_ms() + PROBE_MS;
	for (;;) {	/* until it closes its end, or its time is up */
		struct pollfd q = { p[0], POLLIN, 0 };
		long left = end - now_ms();
		int r = left > 0 ? poll(&q, 1, (int)left) : 0;
		ssize_t k;
		char junk[256];
		if (r < 0 && errno == EINTR)
			continue;
		if (r <= 0)
			break;
		k = read(p[0], junk, sizeof junk);
		if (k <= 0)
			break;
		if (n + k < sizeof out) {
			memcpy(out + n, junk, k);
			n += k;
			out[n] = 0;
		}
	}
	close(p[0]);
	/* a driver that hangs on its way out has drawn right all the same: a moment, and then no more */
	for (code = 0; waitpid(pid, &st, WNOHANG) == 0 && code < 50; code++)
		usleep(10000);
	if (code == 50) {
		kill(pid, SIGKILL);
		while (waitpid(pid, &st, 0) < 0 && errno == EINTR) ;
	}
	{
		const char *b = strstr(out, "\nbuild ");
		d->build = b ? (unsigned)strtoul(b + 7, NULL, 16) : 0;
	}
	out[strcspn(out, "\n")] = 0;
	if (code == 50)
		snprintf(why, sizeof why, "stuck");
	else if (WIFSIGNALED(st) && WTERMSIG(st) == SIGALRM)
		snprintf(why, sizeof why, "does not answer");
	else if (WIFSIGNALED(st))
		snprintf(why, sizeof why, "crashed (signal %d)", WTERMSIG(st));
	else
		snprintf(why, sizeof why, "%s", WEXITSTATUS(st) == 0 ? "works" : WEXITSTATUS(st) == 2 ? "does not load" :
			WEXITSTATUS(st) == 4 ? "draws wrong" : WEXITSTATUS(st) == 5 ? "is not a graphics chip" :
			WEXITSTATUS(st) == 126 ? "not tried: ptvk_probe is missing" : "fails");
	{
		char line[1400];
		snprintf(line, sizeof line, "driver %s %s: %s. %s", d->lib, d->icd, why, out);
		if (log)
			log(line);
	}
	if (code == 50 || !WIFEXITED(st) || WEXITSTATUS(st))
		return 0;
	snprintf(d->gpu, sizeof d->gpu, "%.127s", out);
	return 1;
}

static int there(const char *f) { return access(f, R_OK) == 0; }

static int candidate(const char *dir, struct ptvk_driver *d, void (*log)(const char *),
	const char *lib, const char *icd, const char *pre, int direct, int system)
{
	memset(d, 0, sizeof *d);
	snprintf(d->lib, sizeof d->lib, "%s", lib);
	snprintf(d->icd, sizeof d->icd, "%s", icd);
	snprintf(d->pre, sizeof d->pre, "%s", pre && there(pre) ? pre : "");
	d->direct = direct;
	d->system = system;
	return try_driver(dir, d, log);
}

/* "library_path" of a driver's .json, a path relative to it made whole. */
static int json_library(const char *json, char *lib, size_t n)
{
	char t[4096], *p, *q;
	FILE *f = fopen(json, "r");
	size_t k = f ? fread(t, 1, sizeof t - 1, f) : 0;
	if (f)
		fclose(f);
	t[k] = 0;
	if (!(p = strstr(t, "\"library_path\"")) || !(p = strchr(p + 14, ':')) || !(p = strchr(p, '"')) || !(q = strchr(++p, '"')) || q == p)
		return 0;
	*q = 0;
	if (*p == '/' || !strchr(p, '/'))
		snprintf(lib, n, "%s", p);
	else
		snprintf(lib, n, "%.*s/%s", (int)(strrchr(json, '/') - json), json, p);
	return 1;
}

/* What is installed beyond the usual: every driver registered on this system, one by one (a loader stops at one that
 * crashes, and some systems have no loader), and whatever version of malisx2 SP Kit has. At most MORE of them: each may
 * take its PROBE_MS. */
#define MORE 4
static int other_drivers(const char *dir, struct ptvk_driver *d, void (*log)(const char *))
{
	static const char *const where[] = { "/etc/vulkan/icd.d/*.json", "/usr/share/vulkan/icd.d/*.json",
		"/usr/local/share/vulkan/icd.d/*.json", "/usr/local/etc/vulkan/icd.d/*.json",
#if BITS == 64
		KIT "/lib/libvulkan_*.so" };
	const char *kit_gbm = KIT "/lib/libgbm.so.1";
#else
		KIT "/lib32/libvulkan_*.so" };
	const char *kit_gbm = KIT "/lib32/libgbm.so.1";
#endif
	char lib[512], seen[MORE][512];
	unsigned i, s, n = 0;
	size_t k;
	for (i = 0; i < sizeof where / sizeof *where; i++) {
		glob_t g;
		if (glob(where[i], 0, NULL, &g))
			continue;
		for (k = g.gl_pathc; k-- > 0 && n < MORE;) {	/* the newest version first */
			const char *at = g.gl_pathv[k];
			if (strstr(at, ".json")) {
				if (!json_library(at, lib, sizeof lib))
					continue;
			} else
				snprintf(lib, sizeof lib, "%s", at);
			for (s = 0; s < n && strcmp(seen[s], lib); s++) ;
			if (s < n || strstr(lib, "libmali") || (lib[0] == '/' && !there(lib)))
				continue;	/* libmali was tried before */
			snprintf(seen[n++], sizeof seen[0], "%s", lib);
			if (candidate(dir, d, log, lib, "", kit_gbm, 1, 0)) {
				globfree(&g);
				return 1;
			}
		}
		globfree(&g);
	}
	return 0;
}

int ptvk_find_driver(const char *dir, struct ptvk_driver *d, void (*log)(const char *))
{
	static const char *const loaders[] = { "libvulkan.so.1", "libvulkan.so" };
	static const char *const mali[] = {
		"libmali.so.1", "libmali.so", "/usr/lib/" TRIPLET "/libmali*.so*", "/usr/local/lib/" TRIPLET "/libmali*.so*",
#if BITS == 64
		"/usr/lib64/libmali*.so*",
#else
		"/usr/lib32/libmali*.so*",
#endif
		"/usr/lib/libmali*.so*" };
	const char *e = getenv("PTVK_DRIVER"), *l = NULL;
	char f[700], pre[700], seen[8][512];
	unsigned i, nseen = 0;

	for (i = 0; i < 2 && !l; i++) {
		void *h = dlopen(loaders[i], RTLD_LAZY | RTLD_LOCAL);
		if (h) {
			l = loaders[i];
			dlclose(h);
		}
	}
	if (e && *e) {
		size_t n = strlen(e);
		if (!strcmp(e, "none"))
			return 0;
		if (n > 5 && !strcmp(e + n - 5, ".json"))
			return l && candidate(dir, d, log, l, e, KIT "/lib/libgbm.so.1", 0, 0);
		return candidate(dir, d, log, e, "", KIT "/lib/libgbm.so.1", 1, 0);
	}
	if (l && candidate(dir, d, log, l, "", NULL, 0, 1))
		return 1;
	for (i = 0; i < sizeof mali / sizeof *mali; i++) {
		glob_t g;
		size_t k;
		if (mali[i][0] != '/') {
			void *h = dlopen(mali[i], RTLD_LAZY | RTLD_LOCAL);
			int vk = h && (dlsym(h, "vk_icdGetInstanceProcAddr") || dlsym(h, "vkGetInstanceProcAddr"));
			/* not closed: ARM's driver does not like being loaded twice in a process */
			if (vk && candidate(dir, d, log, mali[i], "", NULL, 1, 0))
				return 1;
			if (vk)
				break;	/* the same file under its other names */
			continue;
		}
		if (glob(mali[i], 0, NULL, &g))
			continue;
		for (k = 0; k < g.gl_pathc && nseen < 8; k++) {
			char *real = realpath(g.gl_pathv[k], NULL);
			unsigned s;
			if (!real)
				continue;
			for (s = 0; s < nseen && strcmp(seen[s], real); s++) ;
			if (s == nseen) {
				snprintf(seen[nseen++], sizeof seen[0], "%s", real);
				if (candidate(dir, d, log, real, "", NULL, 1, 0)) {
					free(real);
					globfree(&g);
					return 1;
				}
			}
			free(real);
		}
		globfree(&g);
	}
	if (other_drivers(dir, d, log))
		return 1;
#if BITS == 64
	{	/* the one the PixelTether app brings (backend/vkdriver.py): in its store, or next to this core */
		const char *at[3] = { getenv("PTVK_DRIVER_DIR"), NULL, NULL };
		char own[512] = "", *real = NULL;
		Dl_info me;
		void *gbm = dlopen("libgbm.so.1", RTLD_LAZY | RTLD_LOCAL);	/* the system's own, if it has one */
		if (dladdr((void *)ptvk_find_driver, &me) && me.dli_fname && strchr(me.dli_fname, '/')) {
			snprintf(own, sizeof own, "%s", me.dli_fname);
			at[1] = own;
			if ((at[2] = real = realpath(own, NULL)))
				*strrchr(real, '/') = 0;
			*strrchr(own, '/') = 0;
		}
		for (i = 0; i < 3; i++) {
			if (!at[i] || !*at[i] || (i == 2 && !strcmp(own, real)))
				continue;
			snprintf(f, sizeof f, "%s/malisx2_pixeltether_driver.so", at[i]);
			snprintf(pre, sizeof pre, "%s/gbm_pixeltether_driver.so", at[i]);
			if (there(f) && candidate(dir, d, log, f, "", gbm ? NULL : pre, 1, 0)) {
				free(real);
				return 1;
			}
		}
		free(real);
	}
#endif
	memset(d, 0, sizeof *d);
	return 0;
}
