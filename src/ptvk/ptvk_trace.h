/* ptvk_trace.h: what a core did, for a report of a problem. Part of ptvk.c.
 * Off unless the core option "PixelTether: Write Logs" is on (or in a test build, -DPTVK_TEST_BUILD). PixelTether-<core>-debug.txt, next to
 * the game: every step of the start, what the GPU's driver says, pictures, threads that stop, and where it crashed. Each line reaches
 * the card at once, so that it is there after a console had to be switched off. Nothing about the user but the game's file name. */
#include <fcntl.h>
#include <signal.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <dirent.h>
#include <ucontext.h>

static struct {
	bool on;
	int fd;
	double start;
	const char *volatile step;	/* what it is doing */
	volatile unsigned frames;
	unsigned shown, black, lines, errors;
	double run, worst;
	double last;			/* when the last line of frames was written */
	unsigned last_frames, last_shown;
	volatile double beat;
	pthread_t watch;
	bool watching;
	volatile bool stop;
	struct sigaction old[32];
} T = { .fd = -1 };

static void trace_raw(const char *t, size_t n, bool sure)
{
	ssize_t r = write(T.fd, t, n);
	(void)r;
	if (sure)
		fdatasync(T.fd);
}
static void trace_v(const char *f, va_list a)
{
	char b[900];
	int n, m;
	if (!T.on || T.lines > 4000)
		return;
	T.lines++;
	n = snprintf(b, sizeof b, "%9.3f  ", (now_ms() - T.start) / 1e3);
	m = vsnprintf(b + n, sizeof b - n - 1, f, a);
	n += m < 0 ? 0 : m >= (int)sizeof b - n - 1 ? (int)sizeof b - n - 2 : m;
	b[n++] = '\n';
	trace_raw(b, (size_t)n, true);
}
__attribute__((format(printf, 1, 2))) static void trace(const char *f, ...)
{
	va_list a;
	va_start(a, f);
	trace_v(f, a);
	va_end(a);
}
#define STEP(s) do { if (T.on) { T.step = s; T.beat = now_ms(); trace("> %s", s); } } while (0)

/* ---- a crash. (Only what may be called from a signal.) */
static size_t put_s(char *b, size_t n, const char *s) { while (*s) b[n++] = *s++; return n; }
static size_t put_x(char *b, size_t n, uintptr_t v)
{
	int i = (int)sizeof v * 8 - 4;
	while (i > 0 && !(v >> i))
		i -= 4;
	for (; i >= 0; i -= 4)
		b[n++] = "0123456789abcdef"[v >> i & 15];
	return n;
}
static char maps[1 << 19];
static size_t maps_n;
static uintptr_t hex_at(const char **p)
{
	uintptr_t v = 0;
	for (;; (*p)++) {
		char c = **p;
		if (c >= '0' && c <= '9') v = v << 4 | (uintptr_t)(c - '0');
		else if (c >= 'a' && c <= 'f') v = v << 4 | (uintptr_t)(c - 'a' + 10);
		else return v;
	}
}
/* "library+offset in its file"; false: not code */
static bool put_where(char *b, size_t *n, uintptr_t at, bool any)
{
	const char *p = maps, *end = maps + maps_n;
	while (p < end) {
		const char *line = p, *name, *q;
		uintptr_t from = hex_at(&p), to, off;
		bool code;
		p++;
		to = hex_at(&p);
		code = p[1] == 'r' && p[3] == 'x';
		p += 6;
		off = hex_at(&p);
		while (p < end && *p != '\n')
			p++;
		if (at >= from && at < to) {
			if (!code && !any)
				return false;
			for (name = q = line; q < p; q++)
				if (*q == '/' || *q == '[' || *q == ' ')
					name = q + 1;
			if (name == p)
				*n = put_s(b, *n, "(made code)");
			for (q = name; q < p && q < name + 60; q++)
				b[(*n)++] = *q;
			b[(*n)++] = '+';
			*n = put_x(b, *n, at - from + off);
			return true;
		}
		p++;
	}
	return false;
}
static void trace_crash(int sig, siginfo_t *si, void *ctx)
{
	static volatile int once;
	char b[1200];
	size_t n = 0;
	struct sigaction *old = &T.old[sig & 31];
	if (T.on && !__sync_lock_test_and_set(&once, 1)) {
		uintptr_t pc = 0, lr = 0, sp = 0, i;
		int fd = open("/proc/self/maps", O_RDONLY | O_CLOEXEC), found = 0;
		ssize_t r;
		while (fd >= 0 && maps_n < sizeof maps - 1 && (r = read(fd, maps + maps_n, sizeof maps - 1 - maps_n)) > 0)
			maps_n += (size_t)r;
#if defined(__aarch64__)
		const mcontext_t *m = &((ucontext_t *)ctx)->uc_mcontext;
		pc = m->pc; lr = m->regs[30]; sp = m->sp;
#elif defined(__arm__)
		const mcontext_t *m = &((ucontext_t *)ctx)->uc_mcontext;
		pc = m->arm_pc; lr = m->arm_lr; sp = m->arm_sp;
#elif defined(__x86_64__) && defined(REG_RIP)
		pc = (uintptr_t)((ucontext_t *)ctx)->uc_mcontext.gregs[REG_RIP]; sp = (uintptr_t)((ucontext_t *)ctx)->uc_mcontext.gregs[REG_RSP];
#endif
		n = put_s(b, n, "\n*** CRASH: signal ");
		if (sig > 9) b[n++] = (char)('0' + sig / 10);
		b[n++] = (char)('0' + sig % 10);
		n = put_s(b, n, ", address 0x"); n = put_x(b, n, (uintptr_t)si->si_addr);
		n = put_s(b, n, ", thread 0x"); n = put_x(b, n, (uintptr_t)syscall(SYS_gettid));
		n = put_s(b, n, ", frame 0x"); n = put_x(b, n, T.frames);
		n = put_s(b, n, "\ndoing: "); n = put_s(b, n, T.step ? T.step : "?");
		n = put_s(b, n, "\nat      "); if (!put_where(b, &n, pc, true)) n = put_x(b, n, pc);
		n = put_s(b, n, "\nfrom    "); if (!put_where(b, &n, lr, true)) n = put_x(b, n, lr);
		b[n++] = '\n';
		trace_raw(b, n, true);
#if defined(__aarch64__)
		for (n = 0, i = 0; i < 31; i++) {
			b[n++] = 'x'; if (i > 9) b[n++] = (char)('0' + i / 10); b[n++] = (char)('0' + i % 10); b[n++] = '=';
			n = put_x(b, n, m->regs[i]); b[n++] = i % 8 == 7 || i == 30 ? '\n' : ' ';
		}
		trace_raw(b, n, true);
#endif
		/* whatever on the stack is an address of code: who called, and some that did not */
		for (i = 0; sp && i < 2048 && found < 40; i++) {
			uintptr_t v, a = (sp & ~(uintptr_t)7) + i * sizeof v;
			if (!i || !(a & 4095)) {	/* still the stack? */
				n = 0;
				if (!put_where(b, &n, a, true))
					break;
			}
			v = *(const uintptr_t *)a;
			n = put_s(b, 0, "stack   ");
			if (v > 65536 && put_where(b, &n, v, false)) {
				b[n++] = '\n';
				trace_raw(b, n, false);
				found++;
			}
		}
		fsync(T.fd);
	}
	/* then whoever was there before: the frontend's own screen */
	if (old->sa_flags & SA_SIGINFO && old->sa_sigaction)
		old->sa_sigaction(sig, si, ctx);
	else if (old->sa_handler != SIG_DFL && old->sa_handler != SIG_IGN && old->sa_handler)
		old->sa_handler(sig);
	else {
		signal(sig, SIG_DFL);
		raise(sig);
	}
}
static const int crashes[] = { SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGABRT };
static void trace_signals(bool put)
{
	unsigned i;
	for (i = 0; i < sizeof crashes / sizeof *crashes; i++) {
		struct sigaction a, now;
		memset(&a, 0, sizeof a);
		a.sa_sigaction = trace_crash;
		a.sa_flags = SA_SIGINFO | SA_ONSTACK;
		if (put)
			sigaction(crashes[i], &a, &T.old[crashes[i]]);
		else if (!sigaction(crashes[i], NULL, &now) && now.sa_flags & SA_SIGINFO && now.sa_sigaction == trace_crash)
			sigaction(crashes[i], &T.old[crashes[i]], NULL);
	}
}

/* ---- nothing moves: what each thread waits for */
static void trace_threads(void)
{
	DIR *d = opendir("/proc/self/task");
	struct dirent *e;
	while (d && (e = readdir(d))) {
		char p[300], name[64], wait[64], stat[512], *q;
		if (*e->d_name == '.')
			continue;
		snprintf(p, sizeof p, "/proc/self/task/%s/comm", e->d_name);
		word_in(p, name, sizeof name);
		snprintf(p, sizeof p, "/proc/self/task/%s/wchan", e->d_name);
		word_in(p, wait, sizeof wait);
		snprintf(p, sizeof p, "/proc/self/task/%s/stat", e->d_name);
		word_in(p, stat, sizeof stat);
		q = strrchr(stat, ')');
		trace("    thread %s %s: state %c, waits in %s", e->d_name, name, q && q[1] ? q[2] : '?', wait);
	}
	if (d)
		closedir(d);
}
static void *trace_watch(void *x)
{
	unsigned told = 0;
	(void)x;
	while (!T.stop) {
		usleep(200000);
		if (now_ms() - T.beat < 3000)
			told = 0;
		else if (told < 2 && now_ms() - T.beat > 3000 * (1 + 4 * told)) {
			trace("!!! nothing for %.1f s, at frame %u, doing: %s (paused?)", (now_ms() - T.beat) / 1e3, T.frames, T.step ? T.step : "?");
			trace_threads();
			told++;
		}
	}
	return NULL;
}

static void trace_begin(const struct retro_game_info *g)
{
	const struct retro_game_info_ext *x = NULL;
	const char *p = g ? g->path : NULL, *end;
	char path[1024], t[128];
	struct utsname u;
	struct stat st;
	bool on = getenv("PTVK_TRACE") || option_is("pixeltether_logs", "enabled");
#ifdef PTVK_TEST_BUILD
	on = true;
#endif
	if (!on || T.on)
		return;
	T.fd = -1;
	/* a game in a .zip: the folder of the .zip, not where the frontend unpacked it */
	if (env(RETRO_ENVIRONMENT_GET_GAME_INFO_EXT, &x) && x && x->archive_path && *x->archive_path == '/')
		p = x->archive_path;
	end = p && *p == '/' ? strrchr(p, '/') : NULL;
	if (end && !strstr(p, "/tmp/") && !strstr(p, "/cache/") && !strstr(p, "/pickles/") &&
	    snprintf(path, sizeof path, "%.*s/PixelTether-" SHORT "-debug.txt", (int)(end - p), p) < (int)sizeof path)
		T.fd = open(path, O_WRONLY | O_CREAT | O_CLOEXEC | O_APPEND | (!stat(path, &st) && st.st_size > 512 << 10 ? O_TRUNC : 0), 0644);
	{	/* not next to the game: the folder of the games all the same */
		static const char *const roms[] = { "/mnt/sdcard/ROMS", "/mnt/mmc/ROMS", "/mnt/union/ROMS", "/roms2", "/roms" };
		unsigned i;
		for (i = 0; T.fd < 0 && i < sizeof roms / sizeof *roms; i++) {
			snprintf(path, sizeof path, "%s/PixelTether-" SHORT "-debug.txt", roms[i]);
			T.fd = open(path, O_WRONLY | O_CREAT | O_CLOEXEC | O_APPEND | (!stat(path, &st) && st.st_size > 512 << 10 ? O_TRUNC : 0), 0644);
		}
	}
	if (T.fd < 0 && our_file(path, sizeof path, "debug-" SHORT ".txt"))
		T.fd = open(path, O_WRONLY | O_CREAT | O_CLOEXEC | O_APPEND | (!stat(path, &st) && st.st_size > 512 << 10 ? O_TRUNC : 0), 0644);
	if (T.fd < 0)
		return;
	fsync(T.fd);	/* a new file: its name too, for a console that is switched off */
	{
		char *cut = strrchr(path, '/');
		int d = -1;
		if (cut) {
			*cut = 0;
			d = open(path, O_RDONLY | O_CLOEXEC);
			*cut = '/';
		}
		if (d >= 0) {
			fsync(d);
			close(d);
		}
	}
#ifdef SYS_syncfs
	syscall(SYS_syncfs, T.fd);
#endif
	T.on = true;
	T.start = T.beat = T.last = now_ms();
	T.frames = T.shown = T.black = T.lines = T.errors = T.last_frames = T.last_shown = 0;
	T.run = T.worst = 0;
	T.stop = false;
	trace("======== %s", end ? end + 1 : "?");
	trace("this file: %s", path);
	trace(WHAT " " PTVK_VERSION ", built " __DATE__ " " __TIME__);
#ifdef PTVK_TEST_BUILD
	trace("a test build: this log is always on");
#endif
	if (!uname(&u))
		trace("kernel %s %s", u.release, u.machine);
	word_in("/proc/meminfo", t, sizeof t);
	trace("%s", t);
	word_in("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor", t, sizeof t);
	trace("processors %ld, governor %s, up to %ld MHz", sysconf(_SC_NPROCESSORS_ONLN), t, number_in("/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") / 1000);
	trace_signals(true);
	T.watching = !pthread_create(&T.watch, NULL, trace_watch, NULL);
}
static void trace_end(void)
{
	if (!T.on)
		return;
	trace("closed well: %u frames, %u pictures, %u of them black, %u errors of the GPU", T.frames, T.shown, T.black, T.errors);
	T.stop = true;
	if (T.watching)
		pthread_join(T.watch, NULL);
	T.watching = false;
	trace_signals(false);
	T.on = false;
	close(T.fd);
	T.fd = -1;
}
static void trace_frame(double ms)
{
	unsigned n = ++T.frames;
	T.run += ms;
	if (ms > T.worst)
		T.worst = ms;
	T.beat = now_ms();
	if (n <= 3 || n % (n < 1800 ? 60 : 600) == 0) {
		double t = T.beat - T.last;
		unsigned k = n - T.last_frames;
		trace("frame %u: %.1f a second, %u new pictures, %.2f ms each in the core (slowest %.1f)", n, t > 0 ? k * 1e3 / t : 0, T.shown - T.last_shown, T.run / k, T.worst);
		T.last = now_ms();
		T.last_frames = n;
		T.last_shown = T.shown;
		T.run = T.worst = 0;
	}
}
static void trace_picture(const void *data, unsigned w, unsigned h, size_t pitch)
{
	static unsigned was_w, was_h;
	static int was = -1;
	unsigned i, lit = 0;
	if (!data || data == RETRO_HW_FRAME_BUFFER_VALID || !w || !h)
		return;
	for (i = 0; i < 256; i++)	/* (few reads: the memory may be slow) */
		lit += (((const uint32_t *)((const char *)data + (i / 16 * 2 + 1) * h / 32 * pitch))[(i % 16 * 2 + 1) * w / 32] & 0xf0f0f0) != 0;
	if (!T.shown || w != was_w || h != was_h || was != (lit != 0))
		trace("picture %u at frame %u: %ux%u, %s", T.shown, T.frames, w, h, lit ? "something in it" : "black");
	was_w = w;
	was_h = h;
	was = lit != 0;
	T.shown++;
	T.black += !lit;
}
