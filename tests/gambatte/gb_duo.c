/* gb_duo.c - two-console serial exchange harness for the PixelTether Gambatte core.
 * Public domain / CC0.
 *
 * One executable.  The parent forks one or two child "consoles" (PROCESSES, because
 * PIXELTETHER_STATUS is process-wide); each child dlopen()s the core, loads a
 * test ROM (tests/gambatte/gen_link_roms.py) and is driven over a pipe.  The child plays the
 * frontend: it answers the environment calls (language, options, messages, throttle
 * state, fast-forward override) and records them.  Everything runs over loopback.
 * Children keep calling retro_run while idle (otherwise the core's stall watchdog
 * would, correctly, treat them as a menu).
 *
 * usage: gb_duo <core.so> <romdir> <logdir> <tag> <scenario>
 *   scenarios: link link_guestfirst stall nopeer notconn default_off manual
 *              relay relay_manual (need tools/t_relay_gambatte.sh: netns ptrelA/ptrelB + relays;
 *              tools/t_utun.sh overrides per console: GB_NETNS_A/B, GB_LOCAL_A/B, GB_PEER_A/B,
 *              GB_VIA_A/B (status.json usb_via) and GB_SERVER_DIGITS)
 *              auth badkey rawpeer protect throttle wire
 *              l2 (R2 link toggle, L2 = frontend fast forward), sameid (identity, same game)
 *              ir (1.1.0 infrared, ROMs ir_tx.gbc / ir_rx.gbc): GB_IR_A/B=0|1, GB_CABLE_A/B=0|1 set the
 *              core options "Infrared (GBC)" / "Link Cable (PixelTether)"; GB_EXPECT_IR=0|1 overrides
 *              the expected infrared result (mixed versions)
 *   GB_CORE_B=<core.so>: console B runs another core build (mixed versions, e.g. the v0.8.0 core)
 * exit status 0 only if every check passed.
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <stdint.h>
#include <unistd.h>
#include <grp.h>
#include <fcntl.h>
#include <errno.h>
#include <time.h>
#include <poll.h>
#include <dlfcn.h>
#include <sched.h>
#include <signal.h>
#include <sys/wait.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include "libretro.h"
#include "pt_wire.h"

/* ------------------------------------------------------------------ */
/* child side                                                          */
/* ------------------------------------------------------------------ */
typedef struct { char key[96]; char val[64]; } Opt;
static Opt g_opts[64];
static int g_nopts, g_dirty;
static unsigned g_lang;
static int g_out = -1, g_in = -1;
static unsigned long g_runs;
static char g_dir[256];
static unsigned char *g_ram;
static char g_role = '?';
static unsigned g_throttle;          /* mode reported by GET_THROTTLE_STATE */
static int g_ff_inhibit_calls, g_ff_release_calls, g_ff_last_inhibit = -1, g_ff_last_ff = -1;
static unsigned g_btn;                /* buttons held (bit = RETRO_DEVICE_ID_JOYPAD_*) */
static int g_setvar_ok, g_nsetvar;    /* answer SET_VARIABLE (GB_SETVAR=1), calls seen */
static void *g_blob;
static size_t g_bloblen;

static void (*p_set_env)(retro_environment_t);
static void (*p_init)(void);
static void (*p_set_video)(retro_video_refresh_t);
static void (*p_set_as)(retro_audio_sample_t);
static void (*p_set_asb)(retro_audio_sample_batch_t);
static void (*p_set_poll)(retro_input_poll_t);
static void (*p_set_state)(retro_input_state_t);
static bool (*p_load)(const struct retro_game_info *);
static void (*p_run)(void);
static void *(*p_mem)(unsigned);
static size_t (*p_memsize)(unsigned);
static void (*p_unload)(void);
static void (*p_deinit)(void);
static size_t (*p_ser_size)(void);
static bool (*p_ser)(void *, size_t);
static bool (*p_unser)(const void *, size_t);
static void (*p_reset)(void);
static void (*p_cheat_set)(unsigned, bool, const char *);
static void (*p_cheat_reset)(void);

static long long now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}
static long long now_us_mono(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (long long)ts.tv_sec * 1000000LL + ts.tv_nsec / 1000;
}

static void emit(const char *fmt, ...)
{
	char b[512];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(b, sizeof(b) - 2, fmt, ap);
	va_end(ap);
	if (n > (int)sizeof(b) - 2) n = sizeof(b) - 2;
	b[n++] = '\n';
	if (write(g_out, b, n) < 0) {}
}

static void set_opt(const char *k, const char *v)
{
	for (int i = 0; i < g_nopts; i++)
		if (!strcmp(g_opts[i].key, k)) {
			snprintf(g_opts[i].val, sizeof(g_opts[i].val), "%s", v);
			g_dirty = 1;
			return;
		}
	snprintf(g_opts[g_nopts].key, sizeof(g_opts[0].key), "%s", k);
	snprintf(g_opts[g_nopts].val, sizeof(g_opts[0].val), "%s", v);
	g_nopts++;
	g_dirty = 1;
}

static void log_cb(enum retro_log_level lvl, const char *fmt, ...)
{
	char b[400];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(b, sizeof(b), fmt, ap);
	va_end(ap);
	fprintf(stderr, "[core %d] %s", (int)lvl, b);
	if (strstr(b, "PixelTether link:")) {
		size_t n = strlen(b);
		while (n && (b[n - 1] == '\n' || b[n - 1] == '\r')) b[--n] = 0;
		emit("L %.300s", b);
	}
}

static bool env_cb(unsigned cmd, void *data)
{
	switch (cmd) {
	case RETRO_ENVIRONMENT_GET_VARIABLE: {
		struct retro_variable *v = data;
		for (int i = 0; i < g_nopts; i++)
			if (!strcmp(g_opts[i].key, v->key)) { v->value = g_opts[i].val; return true; }
		v->value = NULL;
		return false;
	}
	case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
		*(bool *)data = g_dirty ? true : false;
		g_dirty = 0;
		return true;
	case RETRO_ENVIRONMENT_SET_VARIABLE: {
		const struct retro_variable *v = data;
		if (!g_setvar_ok) return false;
		if (!v) return true;                 /* capability query */
		if (!v->key || !v->value) return false;
		set_opt(v->key, v->value);           /* a real frontend echoes it as an option update */
		g_nsetvar++;
		return true;
	}
	case RETRO_ENVIRONMENT_SET_MESSAGE:
		emit("M %s", ((struct retro_message *)data)->msg);
		return true;
	case RETRO_ENVIRONMENT_SET_MESSAGE_EXT:
		emit("M %s", ((struct retro_message_ext *)data)->msg);
		return true;
	case RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE: {
		const struct retro_fastforwarding_override *o = data;
		if (!o) return true;
		g_ff_last_inhibit = o->inhibit_toggle ? 1 : 0;
		g_ff_last_ff = o->fastforward ? 1 : 0;
		if (o->inhibit_toggle) g_ff_inhibit_calls++; else g_ff_release_calls++;
		return true;
	}
	case RETRO_ENVIRONMENT_GET_THROTTLE_STATE: {
		struct retro_throttle_state *t = data;
		t->mode = g_throttle;
		t->rate = 60.0f;
		return true;
	}
	case RETRO_ENVIRONMENT_GET_LANGUAGE:
		*(unsigned *)data = g_lang;
		return true;
	case RETRO_ENVIRONMENT_GET_CAN_DUPE:
		*(bool *)data = true;
		return true;
	case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
	case RETRO_ENVIRONMENT_SET_VARIABLES:
		return true;
	case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
		((struct retro_log_callback *)data)->log = log_cb;
		return true;
	case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
	case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
		*(const char **)data = g_dir;
		return true;
	default:
		return false;
	}
}
static void video_cb(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static void as_cb(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t asb_cb(const int16_t *d, size_t f) { (void)d; return f; }
static void poll_cb(void) {}
static int16_t st_cb(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
	if (port || dev != RETRO_DEVICE_JOYPAD || idx) return 0;
	if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)g_btn;
	return id < 16 ? (g_btn >> id) & 1 : 0;
}

static unsigned expected(char role, unsigned n)
{
	return role == 'M' ? 0x80 + (n % 127) : (n % 127) + 1;
}

static void dump(const char *tag)
{
	unsigned ok = g_ram[1] | g_ram[2] << 8, bad = g_ram[3] | g_ram[4] << 8, none = g_ram[5] | g_ram[6] << 8;
	unsigned sum = g_ram[9] | g_ram[0xA] << 8, fr = g_ram[0xC] | g_ram[0xD] << 8;
	int ringbad = -1, sumok = -1;
	if (bad == 0) {
		ringbad = 0;
		unsigned lo = ok > 256 ? ok - 256 : 0;
		for (unsigned n = lo; n < ok; n++)
			if (g_ram[0x100 + (n & 255)] != expected(g_ram[0], n)) ringbad++;
		unsigned s0 = 0, s1;
		for (unsigned n = 0; n < ok; n++) s0 += expected(g_ram[0], n);
		s1 = s0 + expected(g_ram[0], ok);
		sumok = ((s0 & 0xFFFF) == sum || (s1 & 0xFFFF) == sum) ? 1 : 0;
	}
	emit("R %s role=%c ok=%u bad=%u none=%u sum=%u last=%u idx=%u fr=%u runs=%lu ringbad=%d sumok=%d wr=%u pre=%u",
	     tag, g_ram[0], ok, bad, none, sum, g_ram[7], g_ram[0xB], fr, g_runs, ringbad, sumok, g_ram[0x300],
	     g_ram[0x11] | g_ram[0x12] << 8);
}

static int idle_us = 500;
static int g_bench_mode = 0;
static double g_solo_us_sum = 0.0, g_link_us_sum = 0.0;
static unsigned long g_solo_n = 0, g_link_n = 0, g_stalls = 0;
static int g_pace_us = 0, g_slow_ms = 0, g_jitter_ms = 0;
static uint32_t g_jrng = 0x13579BDFu;

static void frame_sleep(void)
{
	if (g_slow_ms > 0) {
		int extra = 0;
		if (g_jitter_ms > 0) {
			g_jrng = g_jrng * 1664525u + 1013904223u;
			extra = (int)((g_jrng >> 16) % (uint32_t)(g_jitter_ms + 1));
		}
		usleep((useconds_t)((g_slow_ms + extra) * 1000));
	} else if (g_pace_us > 0) {
		usleep((useconds_t)g_pace_us);
	} else if (idle_us) {
		usleep((useconds_t)idle_us);
	}
}

static void frame(void)
{
	long long t0 = now_us_mono();
	p_run();
	long long dt = now_us_mono() - t0;
	g_runs++;
	if (g_bench_mode == 1) {
		g_solo_us_sum += (double)dt;
		g_solo_n++;
	} else if (g_bench_mode == 2) {
		g_link_us_sum += (double)dt;
		g_link_n++;
		if (dt > 2000) g_stalls++;
	}
}

static char cbuf[256];
static int clen;
static int read_cmd(char *out, int timeout_ms)
{
	for (;;) {
		char *nl = memchr(cbuf, '\n', clen);
		if (nl) {
			int n = nl - cbuf;
			memcpy(out, cbuf, n); out[n] = 0;
			memmove(cbuf, nl + 1, clen - n - 1);
			clen -= n + 1;
			return 1;
		}
		struct pollfd p = { g_in, POLLIN, 0 };
		int r = poll(&p, 1, timeout_ms);
		if (r <= 0) return 0;
		int n = read(g_in, cbuf + clen, sizeof(cbuf) - clen);
		if (n <= 0) exit(0); /* parent gone */
		clen += n;
		timeout_ms = 0;
	}
}

static int g_sess_mode = 0600;       /* mode of session.json written by the next children */
static const char *g_usb_via = NULL; /* "relay" for the relay scenarios */
static const char *g_server_digits = "127000000001"; /* Network Client server address, 12 digits */

typedef struct {
	const char *core, *rom, *statuspath, *state, *role, *peer, *mode, *name, *window;
	const char *local, *keyhex, *sidhex;
	int qos;
	unsigned lang;
	int port;
	const char *muos;   /* PT_MUOS_LINK_FILE for this console (scenarios muos*) */
	const char *netns;  /* network namespace to enter before loading the core */
	const char *via;    /* status.json usb_via of this console (default g_usb_via) */
} Cfg;

static void write_status(const Cfg *c)
{
	char tmp[300];
	snprintf(tmp, sizeof(tmp), "%s.tmp", c->statuspath);
	FILE *f = fopen(tmp, "w");
	fprintf(f, "{ \"version\": 2, \"state\": \"%s\", \"transport\": \"lan\", \"role\": %s%s%s,\n"
	        "  \"profile\": \"normal\", \"qos\": %s,\n"
	        "  \"protection\": {\"applied\": true, \"suspended\": [\"rewind_enable\"], \"refused\": []},\n"
	        "  \"iface\": null, \"local_ip\": \"%s\", \"peer_ip\": \"%s\", \"peer_name\": null,\n"
	        "  \"since\": 1.0, \"rtt_ms\": null, \"jitter_ms\": null, \"loss_pct\": null,\n"
	        "  \"usb_via\": %s%s%s,\n"
	        "  \"rom_share\": false, \"message\": null, \"daemon_pid\": 1, \"updated\": 1.0 }\n",
	        c->state, c->role ? "\"" : "", c->role ? c->role : "null", c->role ? "\"" : "",
	        c->qos ? "true" : "false", c->local, c->peer,
	        (c->via ? c->via : g_usb_via) ? "\"" : "", c->via ? c->via : g_usb_via ? g_usb_via : "null",
	        (c->via ? c->via : g_usb_via) ? "\"" : "");
	fclose(f);
	rename(tmp, c->statuspath);
	/* credentials: session.json (mode 0600) in the same directory as status.json, never in status.json */
	if (c->sidhex && c->keyhex) {
		char sp[330], sj[340];
		snprintf(sp, sizeof(sp), "%s", c->statuspath);
		char *sl = strrchr(sp, '/');
		if (sl) *sl = 0;
		snprintf(sj, sizeof(sj), "%s/session.json", sp);
		unlink(sj);
		int fd = open(sj, O_WRONLY | O_CREAT | O_TRUNC, 0600);
		if (fd >= 0) {
			char jb[200];
			int n = snprintf(jb, sizeof(jb), "{\"session_id\": \"%s\", \"session_key\": \"%s\"}\n", c->sidhex, c->keyhex);
			if (write(fd, jb, n) < 0) {}
			fchmod(fd, g_sess_mode);
			/* tools/t_coreipc.sh: files owned by the player (dArkOS: app as root through sudo) */
			if (getenv("GB_SESS_UID")) {
				uid_t u = (uid_t)atoi(getenv("GB_SESS_UID"));
				if (fchown(fd, u, u) < 0) {}
				if (chown(c->statuspath, u, u) < 0) {}
				if (chown(sp, u, u) < 0) {}
			}
			close(fd);
		}
	}
	if (getenv("GB_CHILD_UID")) {            /* the core runs as another uid: it must reach the directory */
		char sp[330];
		snprintf(sp, sizeof(sp), "%s", c->statuspath);
		char *sl = strrchr(sp, '/');
		if (sl) { *sl = 0; chmod(sp, 0755); }
	}
}

static void child_load(const Cfg *c)
{
	setenv("PIXELTETHER_STATUS", c->statuspath, 1);
	if (c->muos) { setenv("PT_MUOS_LINK_FILE", c->muos, 1); setenv("PT_MUOS_ALLOW_LOOPBACK", "1", 1); }
	if (c->netns) {
		char np[200]; snprintf(np, sizeof(np), "/var/run/netns/%s", c->netns);
		int nfd = open(np, O_RDONLY);
		if (nfd < 0 || setns(nfd, CLONE_NEWNET)) { emit("E setns %s", c->netns); exit(2); }
		close(nfd);
	}
	if (c->window) setenv("PIXELTETHER_LINK_WINDOW_MS", c->window, 1);
	g_lang = c->lang;
	write_status(c);
	if (getenv("GB_CHILD_UID")) {            /* tools/t_coreipc.sh: the core runs as the player, files stay root's */
		uid_t u = (uid_t)atoi(getenv("GB_CHILD_UID"));
		if (g_dir[0] && chown(g_dir, u, u) < 0) {}   /* its save directory */
		if (setgroups(0, NULL) || setgid(u) || setuid(u)) { emit("E drop privileges"); exit(2); }
	}
	void *h = dlopen(c->core, RTLD_NOW | RTLD_LOCAL);
	if (!h) { emit("E dlopen %s", dlerror()); exit(2); }
#define SYM(v, n) do { *(void **)&v = dlsym(h, n); if (!v) { emit("E sym %s", n); exit(2); } } while (0)
	SYM(p_set_env, "retro_set_environment"); SYM(p_init, "retro_init");
	SYM(p_set_video, "retro_set_video_refresh"); SYM(p_set_as, "retro_set_audio_sample");
	SYM(p_set_asb, "retro_set_audio_sample_batch"); SYM(p_set_poll, "retro_set_input_poll");
	SYM(p_set_state, "retro_set_input_state"); SYM(p_load, "retro_load_game");
	SYM(p_run, "retro_run"); SYM(p_mem, "retro_get_memory_data"); SYM(p_memsize, "retro_get_memory_size");
	SYM(p_unload, "retro_unload_game"); SYM(p_deinit, "retro_deinit");
	SYM(p_ser_size, "retro_serialize_size"); SYM(p_ser, "retro_serialize"); SYM(p_unser, "retro_unserialize");
	SYM(p_reset, "retro_reset"); SYM(p_cheat_set, "retro_cheat_set"); SYM(p_cheat_reset, "retro_cheat_reset");
	p_set_env(env_cb);
	p_init();
	p_set_video(video_cb); p_set_as(as_cb); p_set_asb(asb_cb); p_set_poll(poll_cb); p_set_state(st_cb);

	if (!strcmp(c->mode, "direct")) set_opt("gambatte_gb_link_mode", "Direct Link Auto");
	else if (!strcmp(c->mode, "server")) set_opt("gambatte_gb_link_mode", "Network Server");
	else if (!strcmp(c->mode, "client")) set_opt("gambatte_gb_link_mode", "Network Client");
	else set_opt("gambatte_gb_link_mode", "Not Connected");
	if (c->port) {
		char b[16]; snprintf(b, sizeof(b), "%d", c->port);
		set_opt("gambatte_gb_link_network_port", b);
		const char *digits = g_server_digits; /* default 127.000.000.001 */
		for (int i = 0; i < 12; i++) {
			char k[64], v[2] = { digits[i], 0 };
			snprintf(k, sizeof(k), "gambatte_gb_link_network_server_ip_%d", i + 1);
			set_opt(k, v);
		}
	}
	{   /* scenario ir: per-console infrared / cable options */
		const char *nm = c->name && c->name[0] == 'B' ? "B" : "A";
		char k[32];
		snprintf(k, sizeof(k), "GB_IR_%s", nm);
		if (getenv(k)) set_opt("gambatte_pt_ir", !strcmp(getenv(k), "1") ? "enabled" : "disabled");
		snprintf(k, sizeof(k), "GB_CABLE_%s", nm);
		if (getenv(k)) set_opt("gambatte_pt_cable", !strcmp(getenv(k), "1") ? "enabled" : "disabled");
	}
	FILE *f = fopen(c->rom, "rb");
	if (!f) { emit("E rom %s", c->rom); exit(2); }
	static unsigned char rom[0x8000];
	size_t n = fread(rom, 1, sizeof(rom), f);
	fclose(f);
	struct retro_game_info gi = { c->rom, rom, n, NULL };
	if (!p_load(&gi)) { emit("E load"); exit(2); }
	g_ram = p_mem(RETRO_MEMORY_SYSTEM_RAM);
	if (!g_ram) { emit("E noram"); exit(2); }
	g_dirty = 0;
	emit("R loaded");
}

static void child_main(const Cfg *c, int in_fd, int out_fd)
{
	g_in = in_fd; g_out = out_fd;
	g_setvar_ok = getenv("GB_SETVAR") && !strcmp(getenv("GB_SETVAR"), "1");
	snprintf(g_dir, sizeof(g_dir), "%s.d", c->statuspath);
	mkdir(g_dir, 0700);
	char cmd[256];
	for (;;) { /* wait for GO without touching the core */
		if (read_cmd(cmd, 1000) && !strcmp(cmd, "GO")) break;
	}
	child_load(c);
	if (!strcmp(c->mode, "server") || !strcmp(c->mode, "client")) idle_us = 0;
	for (;;) {
		if (!read_cmd(cmd, 0)) {
			frame();
			frame_sleep();
			continue;
		}
		unsigned a = 0, b = 0, cc = 0;
		if (!strcmp(cmd, "QUIT")) {
			p_unload(); p_deinit();
			emit("R bye");
			exit(0);
		} else if (sscanf(cmd, "RUN_OK %u %u", &a, &b) == 2) {
			long long end = now_ms() + b;
			unsigned ok;
			do {
				frame();
				frame_sleep();
				ok = g_ram[1] | g_ram[2] << 8;
			} while (ok < a && now_ms() < end);
			dump(ok >= a ? "reached" : "timeout");
		} else if (sscanf(cmd, "RUN_MS %u", &a) == 1) {
			long long end = now_ms() + a;
			while (now_ms() < end) { frame(); frame_sleep(); }
			dump("ran");
		} else if (sscanf(cmd, "BENCH %u", &a) == 1) {
			g_bench_mode = (int)a;
			if (a == 1) { g_solo_us_sum = 0; g_solo_n = 0; }
			if (a == 2) { g_link_us_sum = 0; g_link_n = 0; g_stalls = 0; }
			emit("R bench %u", a);
		} else if (sscanf(cmd, "SLOW %u %u %u", &a, &b, &cc) == 3) {
			g_pace_us = (int)a; g_slow_ms = (int)b; g_jitter_ms = (int)cc;
			emit("R slow %u %u %u", a, b, cc);
		} else if (!strcmp(cmd, "STATS")) {
			double su = g_solo_n ? g_solo_us_sum / (double)g_solo_n : 0.0;
			double lu = g_link_n ? g_link_us_sum / (double)g_link_n : 0.0;
			emit("R stats solo_us=%.1f link_us=%.1f stalls=%lu solo_n=%lu link_n=%lu",
			     su, lu, g_stalls, g_solo_n, g_link_n);
		} else if (sscanf(cmd, "STALL %u", &a) == 1) {
			usleep(a * 1000); /* frontend menu: retro_run not called */
			emit("R stalled");
		} else if (!strcmp(cmd, "RESELECT")) {
			set_opt("gambatte_gb_link_mode", "Not Connected");
			frame(); frame();
			set_opt("gambatte_gb_link_mode", "Direct Link Auto");
			frame(); frame();
			emit("R reselected");
		} else if (sscanf(cmd, "THROTTLE %u", &a) == 1) {
			g_throttle = a;
			emit("R throttle %u", a);
		} else if (!strcmp(cmd, "SER")) {      /* what a frontend does for save state / rewind / run-ahead */
			size_t n = p_ser_size();
			void *buf = malloc(n ? n : 1);
			bool r = p_ser(buf, n);
			if (r) { free(g_blob); g_blob = buf; g_bloblen = n; } else free(buf);
			emit("R ser ret=%d size=%zu", r ? 1 : 0, n);
		} else if (!strcmp(cmd, "UNSER")) {    /* load state */
			size_t n = g_blob ? g_bloblen : p_ser_size();
			void *buf = g_blob ? g_blob : calloc(1, n ? n : 1);
			bool r = p_unser(buf, n);
			if (buf != g_blob) free(buf);
			emit("R unser ret=%d size=%zu", r ? 1 : 0, n);
		} else if (!strcmp(cmd, "CHEAT")) {    /* GameShark 01 42 -> C300 */
			p_cheat_set(0, true, "014200C3");
			for (int i = 0; i < 5; i++) frame();
			dump("cheat");
		} else if (!strcmp(cmd, "CHEATRESET")) {
			p_cheat_reset();
			emit("R cheatreset");
		} else if (!strcmp(cmd, "RESET")) {
			p_reset();
			for (int i = 0; i < 3; i++) frame();
			dump("reset");
		} else if (!strcmp(cmd, "FF")) {
			emit("R ff set=%d rel=%d last_inhibit=%d last_ff=%d", g_ff_inhibit_calls, g_ff_release_calls,
			     g_ff_last_inhibit, g_ff_last_ff);
		} else if (!strcmp(cmd, "SAVE")) {     /* frontend persists the game save (SRAM) */
			size_t n = p_memsize(RETRO_MEMORY_SAVE_RAM);
			unsigned char *d = p_mem(RETRO_MEMORY_SAVE_RAM);
			char path[300];
			snprintf(path, sizeof(path), "%s/game.sav", g_dir);
			FILE *f = fopen(path, "wb");
			if (f && d) { fwrite(d, 1, n, f); }
			if (f) fclose(f);
			emit("R sram size=%zu v=%u", n, d && n >= 2 ? (unsigned)(d[0] | d[1] << 8) : 0xFFFFu);
		} else if (!strcmp(cmd, "DUMP")) {
			dump("dump");
		} else if (sscanf(cmd, "BTN %u", &a) == 1) {   /* hold these buttons from now on */
			g_btn = a;
			emit("R btn %u", a);
		} else if (!strcmp(cmd, "OPT")) {
			const char *lm = "?";
			for (int i = 0; i < g_nopts; i++) if (!strcmp(g_opts[i].key, "gambatte_gb_link_mode")) lm = g_opts[i].val;
			emit("R opt sets=%d mode=%s", g_nsetvar, lm);
		}
	}
}

/* ------------------------------------------------------------------ */
/* parent side                                                         */
/* ------------------------------------------------------------------ */
typedef struct {
	pid_t pid; int to, from; char lbuf[4096]; int llen;
	char msgs[96][200]; int nmsgs;
	char logs[192][320]; int nlogs;
	char rline[400];
} Child;

static int g_pass, g_fail;
static void check(int cond, const char *fmt, ...)
{
	char b[300];
	va_list ap; va_start(ap, fmt); vsnprintf(b, sizeof(b), fmt, ap); va_end(ap);
	printf("%s: %s\n", cond ? "PASS" : "FAIL", b);
	fflush(stdout);
	if (cond) g_pass++; else g_fail++;
}

static Child *spawn(const Cfg *c, const char *logprefix)
{
	static Child ch[8]; static int nch;
	Child *k = &ch[nch++];
	int p1[2], p2[2];
	if (pipe(p1) || pipe(p2)) { perror("pipe"); exit(2); }
	fflush(stdout);
	pid_t pid = fork();
	if (pid == 0) {
		close(p1[1]); close(p2[0]);
		char lp[400]; snprintf(lp, sizeof(lp), "%s-%s.log", logprefix, c->name);
		int fd = open(lp, O_WRONLY | O_CREAT | O_TRUNC, 0644);
		if (fd >= 0) dup2(fd, 2);
		child_main(c, p1[0], p2[1]);
		_exit(0);
	}
	close(p1[0]); close(p2[1]);
	k->pid = pid; k->to = p1[1]; k->from = p2[0];
	return k;
}

static void send_cmd(Child *k, const char *cmd)
{
	char b[128]; int n = snprintf(b, sizeof(b), "%s\n", cmd);
	if (write(k->to, b, n) < 0) {}
}

/* read lines until an "R " line arrives (stored in rline); M and L lines are recorded */
static int wait_R(Child *k, int timeout_ms)
{
	long long end = now_ms() + timeout_ms;
	for (;;) {
		char *nl = memchr(k->lbuf, '\n', k->llen);
		if (nl) {
			*nl = 0;
			char line[600]; snprintf(line, sizeof(line), "%s", k->lbuf);
			memmove(k->lbuf, nl + 1, k->llen - (nl - k->lbuf) - 1);
			k->llen -= (nl - k->lbuf) + 1;
			if (line[0] == 'M' && line[1] == ' ') {
				if (k->nmsgs < 96) snprintf(k->msgs[k->nmsgs++], 200, "%s", line + 2);
			} else if (line[0] == 'L' && line[1] == ' ') {
				if (k->nlogs < 192) snprintf(k->logs[k->nlogs++], 320, "%s", line + 2);
			} else if (line[0] == 'R' && line[1] == ' ') {
				snprintf(k->rline, sizeof(k->rline), "%s", line + 2);
				return 1;
			} else if (line[0] == 'E') {
				printf("child error: %s\n", line);
				return 0;
			}
			continue;
		}
		long long left = end - now_ms();
		if (left < 0) return 0;
		struct pollfd p = { k->from, POLLIN, 0 };
		if (poll(&p, 1, (int)left) <= 0) return 0;
		int n = read(k->from, k->lbuf + k->llen, sizeof(k->lbuf) - k->llen - 1);
		if (n <= 0) return 0;
		k->llen += n;
	}
}
static long kv(Child *k, const char *key)
{
	char pat[32]; snprintf(pat, sizeof(pat), " %s=", key);
	char *p = strstr(k->rline, pat);
	if (!p) return -999;
	return strtol(p + strlen(pat), NULL, 10);
}
static int count_msg(Child *k, const char *needle)
{
	int c = 0;
	for (int i = 0; i < k->nmsgs; i++) if (strstr(k->msgs[i], needle)) c++;
	return c;
}
static int count_log(Child *k, const char *needle)
{
	int c = 0;
	for (int i = 0; i < k->nlogs; i++) if (strstr(k->logs[i], needle)) c++;
	return c;
}
/* number following key in the LAST log line containing it, -1 if none */
static long log_num(Child *k, const char *key)
{
	for (int i = k->nlogs - 1; i >= 0; i--) {
		char *p = strstr(k->logs[i], key);
		if (p) return strtol(p + strlen(key), NULL, 10);
	}
	return -1;
}
static void dump_msgs(const char *who, Child *k)
{
	for (int i = 0; i < k->nmsgs; i++) printf("  [%s msg %d] %s\n", who, i, k->msgs[i]);
}
static void dump_logs(const char *who, Child *k)
{
	for (int i = 0; i < k->nlogs; i++) printf("  [%s log %d] %s\n", who, i, k->logs[i]);
}
static Child *snap(Child *k, const char *who)
{
	send_cmd(k, "DUMP");
	if (!wait_R(k, 10000)) { check(0, "%s DUMP answered", who); return k; }
	printf("  [%s] %s\n", who, k->rline);
	return k;
}
static int cmd_R(Child *k, const char *cmd, int timeout_ms)
{
	send_cmd(k, cmd);
	int r = wait_R(k, timeout_ms);
	printf("  [%s] %s\n", cmd, r ? k->rline : "(no answer)");
	return r;
}
static void quit_child(Child *k)
{
	send_cmd(k, "QUIT");
	wait_R(k, 5000);
	int st; waitpid(k->pid, &st, 0);
}

/* ---- raw TCP peer (plays a remote console / an attacker) ---- */
static int tcp_connect(const char *local, const char *peer, int port)
{
	int fd = socket(AF_INET, SOCK_STREAM, 0);
	struct sockaddr_in a;
	memset(&a, 0, sizeof(a));
	a.sin_family = AF_INET;
	inet_pton(AF_INET, local, &a.sin_addr);
	if (bind(fd, (struct sockaddr *)&a, sizeof(a)) < 0) { close(fd); return -1; }
	a.sin_port = htons(port);
	inet_pton(AF_INET, peer, &a.sin_addr);
	if (connect(fd, (struct sockaddr *)&a, sizeof(a)) < 0) { close(fd); return -1; }
	return fd;
}
/* 1 = got n bytes, 0 = timeout, -1 = EOF/error */
static int rd_exact(int fd, uint8_t *b, size_t n, int timeout_ms)
{
	size_t got = 0;
	long long end = now_ms() + timeout_ms;
	while (got < n) {
		long long left = end - now_ms();
		if (left < 0) return 0;
		struct pollfd p = { fd, POLLIN, 0 };
		if (poll(&p, 1, (int)left) <= 0) return 0;
		ssize_t r = recv(fd, b + got, n - got, 0);
		if (r <= 0) return -1;
		got += (size_t)r;
	}
	return 1;
}
static int wr_all(int fd, const void *b, size_t n)
{
	return send(fd, b, n, MSG_NOSIGNAL) == (ssize_t)n;
}
/* waits for EOF; 1 if the peer closed within timeout_ms (any bytes read are discarded) */
static int wait_eof(int fd, int timeout_ms)
{
	uint8_t b[256];
	long long end = now_ms() + timeout_ms;
	for (;;) {
		long long left = end - now_ms();
		if (left < 0) return 0;
		struct pollfd p = { fd, POLLIN, 0 };
		if (poll(&p, 1, (int)left) <= 0) return 0;
		ssize_t r = recv(fd, b, sizeof(b), 0);
		if (r <= 0) return 1;
	}
}

typedef struct {
	int fd; uint8_t key[32], sid[8], n_own[16], n_peer[16]; uint32_t tx, rx; uint8_t role, last[PT_FRAME_LEN];
} Raw;

static void rand_bytes(uint8_t *p, size_t n)
{
	int fd = open("/dev/urandom", O_RDONLY);
	if (fd < 0 || read(fd, p, n) != (ssize_t)n) { perror("urandom"); exit(2); }
	close(fd);
}
static int raw_send_hello(Raw *r, int ver, const uint8_t *sid)
{
	uint8_t h[PT_HELLO_LEN];
	h[0] = 'P'; h[1] = 'T'; h[2] = (uint8_t)ver; h[3] = r->role;
	rand_bytes(r->n_own, 16);
	memcpy(h + 4, r->n_own, 16);
	memcpy(h + 20, sid, 8);
	return wr_all(r->fd, h, sizeof(h));
}
static int raw_read_hello(Raw *r, int timeout_ms)
{
	uint8_t h[PT_HELLO_LEN];
	if (rd_exact(r->fd, h, sizeof(h), timeout_ms) != 1) return 0;
	if (h[0] != 'P' || h[1] != 'T' || h[2] != PT_PROTO_VERSION || h[3] != (r->role == 'G' ? 'H' : 'G')) return 0;
	if (memcmp(h + 20, r->sid, 8)) return 0;
	memcpy(r->n_peer, h + 4, 16);
	return 1;
}
static int raw_send_auth(Raw *r, const uint8_t *key)
{
	uint8_t m[PT_AUTH_LEN];
	m[0] = 'A';
	pt_auth_tag(key, r->role, r->n_own, r->n_peer, r->sid, m + 1);
	return wr_all(r->fd, m, sizeof(m));
}
static int raw_read_auth(Raw *r, int timeout_ms)
{
	uint8_t m[PT_AUTH_LEN], want[32];
	if (rd_exact(r->fd, m, sizeof(m), timeout_ms) != 1) return 0;
	pt_auth_tag(r->key, r->role == 'G' ? 'H' : 'G', r->n_peer, r->n_own, r->sid, want);
	return m[0] == 'A' && pt_ct_eq(want, m + 1, 32);
}
static int raw_handshake(Raw *r)
{
	return raw_send_hello(r, PT_PROTO_VERSION, r->sid) && raw_read_hello(r, 3000) &&
	       raw_send_auth(r, r->key) && raw_read_auth(r, 3000);
}
static int raw_send_frame(Raw *r, unsigned data, unsigned flag)
{
	uint8_t pl[2] = { (uint8_t)data, (uint8_t)flag };
	pt_frame_encode(r->key, r->role, r->sid, r->tx, pl, r->last);
	r->tx++;
	return wr_all(r->fd, r->last, PT_FRAME_LEN);
}
/* reads one frame from the core and verifies session id, tag, direction and sequence */
static int raw_recv_frame(Raw *r, uint8_t pl[2], int timeout_ms)
{
	uint8_t f[PT_FRAME_LEN];
	if (rd_exact(r->fd, f, sizeof(f), timeout_ms) != 1) return 0;
	if (pt_frame_check(r->key, r->role == 'G' ? 'H' : 'G', r->sid, r->rx, f, pl) != PT_FRAME_OK) return 0;
	r->rx++;
	return 1;
}

static char g_keyhex[65], g_key2hex[65], g_sidhex[17];
static uint8_t g_key[32], g_key2[32], g_sid[8];
static void tohex(const uint8_t *d, size_t n, char *o) { pt_hex(d, n, o); }

static int hmac_hex_eq(const char *key_hex, size_t klen, const char *msg, size_t mlen, const char *want_hex)
{
	uint8_t k[64], out[32]; char h[65];
	size_t i;
	for (i = 0; i < klen; i++) { unsigned v; sscanf(key_hex + 2 * i, "%2x", &v); k[i] = (uint8_t)v; }
	pt_hmac_sha256(k, klen, (const uint8_t *)msg, mlen, out);
	tohex(out, 32, h);
	return !strcmp(h, want_hex);
}

int main(int argc, char **argv)
{
	if (argc < 6) { fprintf(stderr, "usage: %s core.so romdir logdir tag scenario\n", argv[0]); return 2; }
	const char *core = argv[1], *romdir = argv[2], *logdir = argv[3], *tag = argv[4], *sc = argv[5];
	char mrom[300], srom[300], logp[300], stA[300], stB[300];
	snprintf(mrom, sizeof(mrom), "%s/link_master.gb", romdir);
	snprintf(srom, sizeof(srom), "%s/link_slave.gb", romdir);
	snprintf(logp, sizeof(logp), "%s/gambatte-%s-%s", logdir, sc, tag);
	/* one directory per console: status.json + session.json live together */
	snprintf(stA, sizeof(stA), "%s/status-%s-%s-A/status.json", logdir, sc, tag);
	snprintf(stB, sizeof(stB), "%s/status-%s-%s-B/status.json", logdir, sc, tag);
	{
		char d[320];
		snprintf(d, sizeof(d), "%s/status-%s-%s-A", logdir, sc, tag); mkdir(d, 0700);
		snprintf(d, sizeof(d), "%s/status-%s-%s-B", logdir, sc, tag); mkdir(d, 0700);
	}
	signal(SIGPIPE, SIG_IGN);
	alarm(420);
	rand_bytes(g_key, 32); rand_bytes(g_key2, 32); rand_bytes(g_sid, 8);
	tohex(g_key, 32, g_keyhex); tohex(g_key2, 32, g_key2hex); tohex(g_sid, 8, g_sidhex);
	const unsigned TARGET = (!strcmp(sc, "protect") || !strcmp(sc, "throttle")) ? 120 : 300;
	printf("== scenario %s (%s) core=%s\n", sc, tag, core);

	if (!strcmp(sc, "wire")) {
		/* primitives: RFC 4231 / FIPS 180-4 vectors, frame round trip and rejection codes */
		pt_sha256 s; uint8_t d[32]; char h[65];
		pt_sha256_init(&s); pt_sha256_update(&s, "abc", 3); pt_sha256_final(&s, d); tohex(d, 32, h);
		check(!strcmp(h, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"), "SHA-256(\"abc\") vector");
		check(hmac_hex_eq("0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b", 20, "Hi There", 8,
		      "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"), "HMAC-SHA256 RFC 4231 test case 1");
		check(hmac_hex_eq("4a656665", 4, "what do ya want for nothing?", 28,
		      "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"), "HMAC-SHA256 RFC 4231 test case 2");
		uint8_t pl[2] = { 0x5A, 1 }, out[2], f[PT_FRAME_LEN];
		pt_frame_encode(g_key, 'G', g_sid, 7, pl, f);
		check(pt_frame_check(g_key, 'G', g_sid, 7, f, out) == PT_FRAME_OK && out[0] == 0x5A && out[1] == 1, "valid frame accepted");
		check(pt_frame_check(g_key, 'H', g_sid, 7, f, out) == PT_FRAME_BAD_TAG, "reflected frame (wrong direction) rejected");
		check(pt_frame_check(g_key, 'G', g_sid, 8, f, out) == PT_FRAME_BAD_SEQ, "replayed/out-of-order frame rejected");
		check(pt_frame_check(g_key2, 'G', g_sid, 7, f, out) == PT_FRAME_BAD_TAG, "frame under another key rejected");
		uint8_t sid2[8]; memcpy(sid2, g_sid, 8); sid2[3] ^= 1;
		check(pt_frame_check(g_key, 'G', sid2, 7, f, out) == PT_FRAME_BAD_SID, "frame of another session rejected");
		f[12] = 200;
		check(pt_frame_check(g_key, 'G', g_sid, 7, f, out) == PT_FRAME_BAD_LEN, "oversized length field rejected");
		pt_frame_encode(g_key, 'G', g_sid, 7, pl, f); f[13] ^= 0x80;
		check(pt_frame_check(g_key, 'G', g_sid, 7, f, out) == PT_FRAME_BAD_TAG, "tampered payload rejected");
		check(PT_FRAME_LEN == 23 && PT_HELLO_LEN == 28 && PT_AUTH_LEN == 33, "wire sizes (frame 23, hello 28, auth 33)");
		goto done;
	}

	int is_relay = !strncmp(sc, "relay", 5);
	int manual = !strcmp(sc, "manual") || !strcmp(sc, "relay_manual");
	if (is_relay) {
		g_usb_via = "relay";
		g_server_digits = "127077000002";      /* the peer through the relay: 127.77.0.2 */
		if (getenv("GB_SERVER_DIGITS")) g_server_digits = getenv("GB_SERVER_DIGITS");
	}
	const char *mode_a = manual ? "server" : "direct", *mode_b = manual ? "client" : "direct";
	int port = manual ? 56410 : 0;

	if (!strcmp(sc, "nopeer") || !strcmp(sc, "notconn") || !strcmp(sc, "default_off")) {
		/* single console, game must keep running */
		Cfg a = { core, mrom, stA, !strcmp(sc, "notconn") ? "idle" : "connected", "guest", "127.0.0.1",
		          !strcmp(sc, "default_off") ? "off" : "direct", "A", !strcmp(sc, "nopeer") ? "1500" : NULL,
		          "127.0.0.1", g_keyhex, g_sidhex, 0, RETRO_LANGUAGE_ENGLISH, 0 };
		Cfg b = a; b.name = "B"; b.statuspath = stB; b.lang = RETRO_LANGUAGE_SPANISH;
		Child *A = spawn(&a, logp);
		Child *B = !strcmp(sc, "default_off") ? NULL : spawn(&b, logp);
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A loaded");
		if (B) { send_cmd(B, "GO"); check(wait_R(B, 20000), "B (Spanish) loaded"); }
		send_cmd(A, "RUN_MS 2500"); check(wait_R(A, 20000), "A ran 2.5 s");
		long none0 = kv(A, "none"), ok0 = kv(A, "ok");
		if (B) { send_cmd(B, "RUN_MS 2500"); check(wait_R(B, 20000), "B ran 2.5 s"); }
		snap(A, "A");
		check(kv(A, "ok") == 0 && ok0 == 0, "A: no link-cable data was received (ok=%ld)", kv(A, "ok"));
		check(kv(A, "none") > none0 || kv(A, "none") > 0, "A: master reads 0xFF like an unplugged cable (none=%ld)", kv(A, "none"));
		if (!strcmp(sc, "default_off")) {
			check(A->nmsgs == 0, "Not Connected (upstream default): no message shown (%d)", A->nmsgs);
		} else if (!strcmp(sc, "nopeer")) {
			check(count_msg(A, "Connection not found.") == 1, "A (English): 'Connection not found.' shown exactly once after window (%d)", count_msg(A, "Connection not found."));
			snap(B, "B");
			check(count_msg(B, "Conexi\xc3\xb3n no encontrada.") == 1, "B (Spanish): 'Conexión no encontrada.' shown once (%d)", count_msg(B, "Conexi\xc3\xb3n no encontrada."));
			check(count_msg(A, "connected.") == 0, "no spurious 'connected' message");
			check(count_msg(A, "protection") == 0, "no protection notice without a link");
		} else {
			check(count_msg(A, "Connection not found.") == 1, "A (English): state!=connected -> 'Connection not found.' once (%d)", count_msg(A, "Connection not found."));
			snap(B, "B");
			check(count_msg(B, "Conexi\xc3\xb3n no encontrada.") == 1, "B (Spanish): 'Conexión no encontrada.' once (%d)", count_msg(B, "Conexi\xc3\xb3n no encontrada."));
		}
		dump_msgs("A", A);
		/* game still running: frame counter of the master ROM advances */
		long f1 = kv(A, "fr");
		send_cmd(A, "RUN_MS 300"); wait_R(A, 10000);
		check(kv(A, "fr") > f1, "A: game still running after the failure (fr %ld -> %ld)", f1, kv(A, "fr"));
		quit_child(A); if (B) quit_child(B);
		goto done;
	}

	/* ---------- credentials only from session.json (0600); no fallback ---------- */
	if (!strcmp(sc, "nosession")) {
		Cfg a = { core, mrom, stA, "connected", "guest", "127.0.0.1", "direct", "A", "1500",
		          "127.0.0.1", NULL, NULL, 0, RETRO_LANGUAGE_ENGLISH, 0 };      /* no session.json at all */
		Cfg b = { core, mrom, stB, "connected", "guest", "127.0.0.1", "direct", "B", "1500",
		          "127.0.0.1", g_keyhex, g_sidhex, 0, RETRO_LANGUAGE_SPANISH, 0 }; /* session.json mode 0644 */
		Child *A = spawn(&a, logp);
		g_sess_mode = 0644;
		Child *B = spawn(&b, logp);
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A (no session.json) loaded");
		send_cmd(B, "GO"); check(wait_R(B, 20000), "B (session.json readable by others) loaded");
		send_cmd(A, "RUN_MS 2500"); send_cmd(B, "RUN_MS 2500");
		check(wait_R(A, 30000) && wait_R(B, 30000), "both ran");
		check(count_msg(A, "Connection not found.") == 1, "A: missing session.json -> not connected, 'Connection not found.' (%d)", count_msg(A, "Connection not found."));
		check(count_msg(B, "Conexi\xc3\xb3n no encontrada.") == 1, "B: session.json mode 0644 refused (%d)", count_msg(B, "Conexi\xc3\xb3n no encontrada."));
		check(count_log(A, "listening") + count_log(A, "connecting") + count_log(B, "connecting") == 0, "no socket was even opened");
		check(kv(A, "ok") == 0 && kv(B, "ok") == 0, "no link data");
		quit_child(A); quit_child(B);
		goto done;
	}

	/* ---------- raw peer: handshake rejection, malformed frames, oversized input ---------- */
	if (!strcmp(sc, "rawpeer")) {
		Cfg a = { core, srom, stA, "connected", "host", "127.0.0.1", "direct", "A", NULL,
		          "127.0.0.1", g_keyhex, g_sidhex, 0, RETRO_LANGUAGE_ENGLISH, 0 };
		Child *A = spawn(&a, logp);
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A (slave ROM, host) loaded and listening");
		Raw r; memset(&r, 0, sizeof(r)); r.role = 'G';
		memcpy(r.key, g_key, 32); memcpy(r.sid, g_sid, 8);
		/* 1. version mismatch: peer says pt6 */
		r.fd = tcp_connect("127.0.0.1", "127.0.0.1", 56400);
		check(r.fd >= 0, "raw peer connected to the core");
		raw_send_hello(&r, 6, g_sid);
		check(wait_eof(r.fd, 4000), "pt6 hello (version mismatch): connection closed by the core");
		close(r.fd);
		/* 2. right session id, wrong key */
		r.fd = tcp_connect("127.0.0.1", "127.0.0.1", 56400);
		raw_send_hello(&r, PT_PROTO_VERSION, g_sid);
		int hello_ok = raw_read_hello(&r, 3000);
		raw_send_auth(&r, g_key2);
		check(hello_ok && wait_eof(r.fd, 4000), "wrong key: core answers its hello, then closes after our bad AUTH");
		close(r.fd);
		/* 3. wrong session id */
		r.fd = tcp_connect("127.0.0.1", "127.0.0.1", 56400);
		uint8_t badsid[8]; memcpy(badsid, g_sid, 8); badsid[0] ^= 0x55;
		raw_send_hello(&r, PT_PROTO_VERSION, badsid);
		check(wait_eof(r.fd, 4000), "wrong session id in hello: connection closed");
		close(r.fd);
		/* 4. garbage instead of a hello */
		r.fd = tcp_connect("127.0.0.1", "127.0.0.1", 56400);
		{ uint8_t junk[40]; rand_bytes(junk, sizeof(junk)); junk[0] = 'X'; wr_all(r.fd, junk, sizeof(junk)); }
		check(wait_eof(r.fd, 4000), "garbage handshake: connection closed");
		close(r.fd);
		snap(A, "A");
		check(count_msg(A, "Cable Link connected.") == 0 && kv(A, "ok") == 0, "no link and no game data after the rejected peers");
		/* 5. the real thing */
		r.fd = tcp_connect("127.0.0.1", "127.0.0.1", 56400);
		check(r.fd >= 0 && raw_handshake(&r), "raw peer with the right key authenticates (mutual)");
		/* give the core a few frames to report 'connected' */
		send_cmd(A, "RUN_MS 300"); wait_R(A, 10000);
		const unsigned N = 80;
		unsigned good = 0, repl_ok = 0, inj = 0;
		uint8_t pl[2], frm[PT_FRAME_LEN];
		for (unsigned n = 0; n < N; n++) {
			unsigned t = (n % 127) + 1;
			/* every 8th transfer: inject one malformed item before the valid frame */
			if (n % 8 == 3) {
				unsigned kind = (n / 8) % 7;
				uint8_t tmp[320]; size_t tl = 0;
				switch (kind) {
				case 0: /* bad tag */
					{ uint8_t p2[2] = { 0x11, 0 }; pt_frame_encode(r.key, 'G', r.sid, r.tx, p2, frm); frm[20] ^= 0xFF; memcpy(tmp, frm, 23); tl = 23; }
					break;
				case 1: /* other session id, otherwise well formed */
					{ uint8_t p2[2] = { 0x22, 0 }; pt_frame_encode(r.key, 'G', badsid, r.tx, p2, frm); memcpy(tmp, frm, 23); tl = 23; }
					break;
				case 2: /* bad length byte */
					{ uint8_t p2[2] = { 0x33, 0 }; pt_frame_encode(r.key, 'G', r.sid, r.tx, p2, frm); frm[12] = 0xFF; memcpy(tmp, frm, 23); tl = 23; }
					break;
				case 3: /* replay of the previous valid frame (old sequence, valid tag) */
					memcpy(tmp, r.last, 23); tl = 23;
					break;
				case 4: /* oversized frame: header claims 200 bytes, 200 follow */
					memcpy(tmp, r.sid, 8); tmp[8] = tmp[9] = tmp[10] = 0; tmp[11] = (uint8_t)r.tx; tmp[12] = 200;
					rand_bytes(tmp + 13, 208); tl = 13 + 200 + 8;
					break;
				case 5: /* 7 stray bytes in front of the next frame */
					rand_bytes(tmp, 7); tl = 7;
					break;
				default: /* 100 bytes of noise */
					rand_bytes(tmp, 100); tl = 100;
					break;
				}
				if (kind == 3 && n < 8) { tl = 0; } /* nothing to replay yet */
				if (tl) { wr_all(r.fd, tmp, tl); inj++; }
			}
			if (!raw_send_frame(&r, t, 0)) break;
			if (!raw_recv_frame(&r, pl, 3000)) { printf("  no valid reply for transfer %u\n", n); break; }
			if (pl[0] == 0x80 + (n % 127) && pl[1] == 128) repl_ok++;
			good++;
		}
		check(good == N, "all %u valid frames were answered with a valid, correctly sequenced frame (%u)", N, good);
		check(repl_ok == N, "reply bytes match the slave ROM's expected sequence (%u/%u)", repl_ok, N);
		/* nothing else may come back: dropped frames get no answer */
		{
			uint8_t x[64];
			int rr = rd_exact(r.fd, x, 1, 400);
			check(rr == 0, "no reply for dropped frames (core silent after the last valid answer)");
		}
		send_cmd(A, "RUN_MS 300"); wait_R(A, 10000);
		printf("  [A] %s  (injected %u malformed items)\n", A->rline, inj);
		check(kv(A, "ok") == (long)N, "slave ROM received exactly the %u valid bytes (ok=%ld)", N, kv(A, "ok"));
		check(kv(A, "bad") == 0, "slave ROM never saw malformed data (bad=%ld)", kv(A, "bad"));
		check(kv(A, "ringbad") == 0 && kv(A, "sumok") == 1, "ring log and byte sum clean");
		close(r.fd);
		send_cmd(A, "RUN_MS 600"); wait_R(A, 10000);
		long bf = log_num(A, "bad_frames=");
		printf("  core reports bad_frames=%ld bad_bytes=%ld\n", bf, log_num(A, "bad_bytes="));
		check(inj == 10 && bf >= (long)inj && bf <= (long)inj + 2, "dropped and counted: %ld bad frames for %u injections (7 kinds incl. oversized and noise)", bf, inj);
		check(count_msg(A, "Cable Link version mismatch.") == 1, "version mismatch notice shown once (%d)", count_msg(A, "Cable Link version mismatch."));
		check(count_msg(A, "Cable Link authentication failed.") >= 1 && count_msg(A, "Cable Link authentication failed.") <= 2, "authentication notice shown, rate limited (%d for 3 rejected peers)", count_msg(A, "Cable Link authentication failed."));
		check(count_msg(A, "Cable Link connected.") == 1, "'Cable Link connected.' once after the good peer (%d)", count_msg(A, "Cable Link connected."));
		check(count_log(A, "authenticated (pt7)") == 1, "core logged one successful pt7 authentication");
		check(count_msg(A, "Cable Link disconnected. Normal controls restored.") == 1, "link end notice shown after the peer left");
		dump_msgs("A", A); dump_logs("A", A);
		quit_child(A);
		goto done;
	}

	/* ---------- two real consoles ---------- */
	int is_auth = !strcmp(sc, "auth");
	int is_badkey = !strcmp(sc, "badkey");
	const char *la = is_auth ? "127.0.0.2" : "127.0.0.1", *lb = is_auth ? "127.0.0.3" : "127.0.0.1";
	Cfg a = { core, mrom, stA, "connected", "host", lb, mode_a, "A", is_badkey ? "5000" : NULL,
	          la, g_keyhex, g_sidhex, is_auth ? 1 : 0, RETRO_LANGUAGE_ENGLISH, port };
	const char *core_b = getenv("GB_CORE_B") ? getenv("GB_CORE_B") : core;
	int is_l2 = !strcmp(sc, "l2"), is_sameid = !strcmp(sc, "sameid"), is_ir = !strcmp(sc, "ir");
	if (is_l2) setenv("GB_SETVAR", "1", 1);
	if (!strcmp(sc, "link")) setenv("PIXELTETHER_LINK_STATS_MS", "1000", 1);
	Cfg b = { core_b, is_sameid ? mrom : srom, stB, "connected", "guest", la, mode_b, "B", is_badkey ? "5000" : NULL,
	          lb, is_badkey ? g_key2hex : g_keyhex, g_sidhex, 0, RETRO_LANGUAGE_SPANISH, port };
	if (is_relay) {
		/* each console in its own network namespace, like two real consoles: local 127.77.0.1,
		 * peer 127.77.0.2, everything else crosses the userspace relay */
		a.local = b.local = "127.77.0.1";
		a.peer = b.peer = "127.77.0.2";
		a.netns = "ptrelA"; b.netns = "ptrelB";
		/* t_utun.sh: one console on a kernel TAP (169.254.N.x, "usb_via": "mulink"), the other on utun */
		if (getenv("GB_NETNS_A")) a.netns = getenv("GB_NETNS_A");
		if (getenv("GB_NETNS_B")) b.netns = getenv("GB_NETNS_B");
		if (getenv("GB_LOCAL_A")) a.local = getenv("GB_LOCAL_A");
		if (getenv("GB_PEER_A")) a.peer = getenv("GB_PEER_A");
		if (getenv("GB_VIA_A")) a.via = getenv("GB_VIA_A");
		if (getenv("GB_LOCAL_B")) b.local = getenv("GB_LOCAL_B");
		if (getenv("GB_PEER_B")) b.peer = getenv("GB_PEER_B");
		if (getenv("GB_VIA_B")) b.via = getenv("GB_VIA_B");
	}
	int is_muos = !strncmp(sc, "muos", 4);
	if (is_muos) {
		/* no session.json at all, status.json says "idle" (stale): only the muOS link info is available */
		static char fa[300], fb[300];
		a.state = b.state = "idle"; a.keyhex = a.sidhex = b.keyhex = b.sidhex = NULL;
		if (!strcmp(sc, "muosif")) {
			a.muos = b.muos = "/nonexistent/muos/link";   /* no link file: interface probe on usblink0 */
			a.netns = "ptA"; b.netns = "ptB";
		} else {
			snprintf(fa, sizeof(fa), "%s.link", stA); snprintf(fb, sizeof(fb), "%s.link", stB);
			FILE *f = fopen(fa, "w"); fputs("status=paired\ncable=usb\ninterface=usblink0\nmac=02:00:00:00:00:01\npeer_mac=02:00:00:00:00:02\naddress=127.0.0.2\npeer_address=127.0.0.3\n", f); fclose(f);
			f = fopen(fb, "w"); fputs("status=paired\ncable=usb\ninterface=usblink0\nmac=02:00:00:00:00:02\npeer_mac=02:00:00:00:00:01\naddress=127.0.0.3\npeer_address=127.0.0.2\n", f); fclose(f);
			a.muos = fa; b.muos = fb;
		}
		if (!strcmp(sc, "muos_late")) a.window = "1500";
	}
	if (!strcmp(sc, "stall") || !strcmp(sc, "protect") || is_badkey || is_l2) b.lang = RETRO_LANGUAGE_SPANISH; else b.lang = RETRO_LANGUAGE_ENGLISH;
	if (is_l2) a.mode = b.mode = "off";
	static char irtx[300], irrx[300];
	if (is_ir) {
		snprintf(irtx, sizeof(irtx), "%s/ir_tx.gbc", romdir);
		snprintf(irrx, sizeof(irrx), "%s/ir_rx.gbc", romdir);
		a.rom = irtx; b.rom = irrx;
		b.lang = RETRO_LANGUAGE_SPANISH;
	}
	Child *A = spawn(&a, logp), *B = spawn(&b, logp);

	if (is_ir) {
		int irA = getenv("GB_IR_A") && !strcmp(getenv("GB_IR_A"), "1");
		int irB = getenv("GB_IR_B") && !strcmp(getenv("GB_IR_B"), "1");
		int cabA = !(getenv("GB_CABLE_A") && !strcmp(getenv("GB_CABLE_A"), "0")) || !irA;
		int cabB = !(getenv("GB_CABLE_B") && !strcmp(getenv("GB_CABLE_B"), "0")) || !irB;
		int want_ir = irA && irB;
		if (getenv("GB_EXPECT_IR")) want_ir = !strcmp(getenv("GB_EXPECT_IR"), "1");
		int want_ser = cabA && cabB;
		printf("== ir combination: A ir=%d cable=%d, B ir=%d cable=%d; expect infrared=%d cable=%d\n",
		       irA, cabA, irB, cabB, want_ir, want_ser);
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A loaded (ir_tx.gbc)");
		send_cmd(B, "GO"); check(wait_R(B, 20000), "B loaded (ir_rx.gbc)");
		send_cmd(A, "RUN_MS 7000"); send_cmd(B, "RUN_MS 7000");
		int ra = wait_R(A, 60000);
		long okA = kv(A, "ok"), badA = kv(A, "bad"), darkA = kv(A, "none"), serA = kv(A, "sum"), preA = kv(A, "pre");
		printf("  [A] %s\n", ra ? A->rline : "(no answer)");
		int rb = wait_R(B, 60000);
		long okB = kv(B, "ok");
		printf("  [B] %s\n", rb ? B->rline : "(no answer)");
		check(ra && rb, "both ran 7 s");
		check(count_msg(A, cabA ? "Cable Link connected." : "Link connected (infrared only).") == 1,
		      "A: connected notice (%s)", cabA ? "cable" : "infrared only");
		if (want_ir) {
			check(okA >= 20 && okB >= 20, "infrared rounds: A saw %ld answers, B got %ld pulses (>= 20 each)", okA, okB);
			check(badA - preA <= 2 && darkA <= 2, "infrared: answer timeouts after the first answer %ld (%ld before: link not up yet), "
			      "dark timeouts %ld (<= 2)", badA - preA, preA, darkA);
			check(count_log(A, "infrared: on for both consoles") == 1 && count_log(B, "infrared: on for both consoles") == 1,
			      "both logged infrared on");
			check(count_log(A, "infrared: timelines tied") >= 1, "timelines tied (meet)");
		} else {
			check(okA == 0 && okB == 0, "no infrared light crossed (A %ld, B %ld)", okA, okB);
			if (irA)
				check(count_msg(A, "Infrared is off on the other console") == 1, "A: infrared-missing notice");
			if (!irA && !irB)
				check(count_log(A, "infrared") == 0 && count_log(B, "infrared") == 0, "infrared off: no infrared log lines (as 1.0.x)");
		}
		if (want_ser)
			check(serA >= 20, "cable transfers in the same session: %ld returned 0x5A (>= 20)", serA);
		else
			check(serA == 0, "cable off: no cable data (%ld)", serA);
		check(count_log(A, "closed:") == 0 && count_log(B, "closed:") == 0, "link stayed up the whole time");
		quit_child(A); usleep(300000); quit_child(B);
		if (want_ir)
			check(count_log(A, "infrared totals:") == 1, "A: infrared totals logged at close");
		dump_logs("A", A);
		dump_logs("B", B);
		goto done;
	}

	if (is_sameid) {
		/* both consoles run the same ROM: identity received, no different-game warning */
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A loaded");
		send_cmd(B, "GO"); check(wait_R(B, 20000), "B loaded (same ROM as A)");
		send_cmd(A, "RUN_MS 4000"); send_cmd(B, "RUN_MS 4000");
		check(wait_R(A, 30000) && wait_R(B, 30000), "both ran 4 s");
		check(count_msg(A, "Cable Link connected.") == 1, "linked");
		/* the core build label follows the app version (gambatte-pt<app version>): match its prefix only */
		check(count_log(A, "identity, other console: core=gambatte-pt") == 1 && count_log(A, " rom=link_master.gb") >= 1 &&
		      count_log(B, "identity, other console: core=gambatte-pt") == 1 && count_log(B, " rom=link_master.gb") >= 1,
		      "each console logged the other's identity (core build, ROM)");
		check(count_log(A, "same game on both consoles (sha256 match)") == 1 && count_log(B, "same game on both consoles") == 1,
		      "sha256 match logged on both");
		check(count_msg(A, "different game") == 0 && count_msg(B, "different game") == 0 && count_log(A, "WARNING") == 0,
		      "no different-game warning");
		check(count_log(A, "options, other console: gb_hwmode=") + count_log(A, "options, other console: gb_link_mode=") == 1,
		      "the other console's link options were logged");
		dump_logs("A", A);
		quit_child(A); usleep(300000); quit_child(B);
		check(count_log(A, "closed: content unloaded") == 1, "A: close reason 'content unloaded'");
		check(count_log(B, "closed: the other console closed the link") == 1, "B: close reason 'the other console closed the link'");
		goto done;
	}

	if (is_l2) {
		/* both start with Link mode "Not Connected"; A English host, B Spanish guest */
		const unsigned L2 = 1u << RETRO_DEVICE_ID_JOYPAD_L2, R2 = 1u << RETRO_DEVICE_ID_JOYPAD_R2;
		char bc[32];
#define HOLD(k, mask) do { snprintf(bc, sizeof(bc), "BTN %u", (unsigned)(mask)); cmd_R(k, bc, 5000); } while (0)
#define TAP(k, mask) do { HOLD(k, mask); cmd_R(k, "RUN_MS 250", 10000); HOLD(k, 0); cmd_R(k, "RUN_MS 250", 10000); } while (0)
		const char *wait_en = "Waiting for the other console... Press R2 on the other console too. R2 = cancel.";
		const char *wait_es = "Esperando a la otra consola... Pulsa R2 tambi\xc3\xa9n en la otra consola. R2 = cancelar.";
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A loaded (link mode Not Connected)");
		send_cmd(B, "GO"); check(wait_R(B, 20000), "B loaded (link mode Not Connected)");
		cmd_R(A, "RUN_MS 300", 10000);
		/* L2: the frontend's fast forward, never a link action */
		HOLD(A, L2); cmd_R(A, "RUN_MS 300", 10000); cmd_R(A, "FF", 5000);
		check(kv(A, "set") == 1 && kv(A, "last_ff") == 1, "L2 held: fast-forward override on (set=%ld last_ff=%ld)", kv(A, "set"), kv(A, "last_ff"));
		HOLD(A, 0); cmd_R(A, "RUN_MS 300", 10000); cmd_R(A, "FF", 5000);
		check(kv(A, "rel") == 1 && kv(A, "last_ff") == 0, "L2 released: fast forward off (rel=%ld)", kv(A, "rel"));
		cmd_R(A, "OPT", 5000);
		check(kv(A, "sets") == 0 && count_msg(A, "Waiting") == 0, "L2 changed no option and started no link");
		/* R2: start + pause */
		TAP(A, R2);
		check(count_msg(A, wait_en) >= 1, "R2 starts the link: '%s'", wait_en);
		cmd_R(A, "OPT", 5000);
		check(strstr(A->rline, "mode=Direct Link Auto") && kv(A, "sets") == 1, "core option set to Direct Link Auto (%s)", A->rline);
		snap(A, "A"); long fr0 = kv(A, "fr");
		cmd_R(A, "RUN_MS 1000", 10000);
		check(kv(A, "fr") == fr0, "game paused while waiting (fr %ld -> %ld)", fr0, kv(A, "fr"));
		cmd_R(A, "FF", 5000);
		check(kv(A, "set") == 1, "R2 never touches fast forward (set=%ld)", kv(A, "set"));
		/* second press: cancel */
		TAP(A, R2);
		check(count_msg(A, "Link cancelled.") == 1, "second R2 press cancels: 'Link cancelled.'");
		cmd_R(A, "OPT", 5000);
		check(strstr(A->rline, "mode=Not Connected") && kv(A, "sets") == 2, "option given back (%s)", A->rline);
		snap(A, "A"); fr0 = kv(A, "fr");
		cmd_R(A, "RUN_MS 500", 10000);
		check(kv(A, "fr") > fr0, "game resumed after cancel (fr %ld -> %ld)", fr0, kv(A, "fr"));
		/* held: one action only */
		int w0 = count_msg(A, wait_en);
		HOLD(A, R2); cmd_R(A, "RUN_MS 1500", 10000);
		check(count_msg(A, wait_en) == w0 + 1 && count_msg(A, "Link cancelled.") == 1, "R2 held 1.5 s acts once (waiting %d -> %d)", w0, count_msg(A, wait_en));
		HOLD(A, 0); cmd_R(A, "RUN_MS 200", 10000);
		/* B presses R2 too: both linked */
		TAP(B, R2);
		check(count_msg(B, wait_es) >= 1 || count_msg(B, "Cable Link conectado.") >= 1, "B (Spanish): R2 starts the link");
		snap(A, "A"); snap(B, "B");
		snprintf(bc, sizeof(bc), "RUN_OK %ld 30000", kv(A, "ok") + 60); send_cmd(A, bc);
		snprintf(bc, sizeof(bc), "RUN_OK %ld 30000", kv(B, "ok") + 60); send_cmd(B, bc);
		check(wait_R(A, 40000) && !strncmp(A->rline, "reached", 7) && wait_R(B, 40000) && !strncmp(B->rline, "reached", 7),
		      "R2 on both consoles: linked and exchanging (+60 transfers)");
		check(count_msg(A, "Cable Link connected.") == 1 && count_msg(B, "Cable Link conectado.") == 1, "connected notice once on each");
		cmd_R(B, "OPT", 5000);
		check(strstr(B->rline, "mode=Direct Link Auto") != NULL, "B option in sync (%s)", B->rline);
		/* R2 while linked: the session ends on both */
		TAP(A, R2);
		send_cmd(B, "RUN_MS 800"); wait_R(B, 10000);
		cmd_R(A, "RUN_MS 300", 10000);
		check(count_msg(A, "Cable Link disconnected. Normal controls restored.") == 1, "A: R2 ended the session (notice)");
		check(count_msg(B, "Cable Link desconectado. Funciones normales restauradas.") == 1, "B: the session ended there too (Spanish notice)");
		check(count_log(A, "closed: ended with R2 on this console") == 1, "A log: close reason 'ended with R2 on this console'");
		check(count_log(B, "closed: the other console closed the link") == 1, "B log: close reason 'the other console closed the link'");
		cmd_R(A, "OPT", 5000);
		check(strstr(A->rline, "mode=Not Connected") != NULL, "A: option given back after the session (%s)", A->rline);
		cmd_R(B, "OPT", 5000);
		check(strstr(B->rline, "mode=Not Connected") != NULL, "B: option given back after the session (%s)", B->rline);
		/* no relink by itself */
		send_cmd(A, "RUN_MS 2500"); send_cmd(B, "RUN_MS 2500"); wait_R(A, 20000); wait_R(B, 20000);
		check(count_msg(A, "Cable Link connected.") == 1 && count_msg(B, "Cable Link conectado.") == 1, "no silent reconnect");
		/* L2 after the session: still fast forward only */
		int wa = count_msg(A, "Waiting");
		HOLD(A, L2); cmd_R(A, "RUN_MS 300", 10000); HOLD(A, 0); cmd_R(A, "RUN_MS 300", 10000); cmd_R(A, "FF", 5000);
		check(kv(A, "set") == 2 && kv(A, "rel") == 2 && count_msg(A, "Waiting") == wa, "L2 again: fast forward on/off, no link action (set=%ld rel=%ld)", kv(A, "set"), kv(A, "rel"));
		check(count_msg(A, "L2") == 0 && count_msg(B, "L2") == 0, "no message mentions L2");
		dump_msgs("A", A); dump_msgs("B", B);
		quit_child(A); quit_child(B);
		goto done;
	}

	if (is_badkey) {
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A (host, key 1) loaded");
		send_cmd(B, "GO"); check(wait_R(B, 20000), "B (guest, key 2) loaded");
		send_cmd(A, "RUN_MS 6500"); send_cmd(B, "RUN_MS 6500");
		check(wait_R(A, 60000) && wait_R(B, 60000), "both ran past the link window");
		printf("  [A] %s\n  [B] %s\n", A->rline, B->rline);
		check(count_msg(A, "Cable Link authentication failed.") == 1, "A (English): authentication failure notice (%d)", count_msg(A, "Cable Link authentication failed."));
		check(count_msg(B, "Fall\xc3\xb3 la autenticaci\xc3\xb3n de Cable Link.") == 1, "B (Spanish): authentication failure notice (%d)", count_msg(B, "Fall\xc3\xb3 la autenticaci\xc3\xb3n de Cable Link."));
		check(count_msg(A, "connected.") == 0 && count_msg(B, "conectado.") == 0, "no 'connected' notice on either side");
		check(count_msg(A, "protection") == 0 && count_msg(B, "Protecci") == 0, "protection never engaged");
		check(count_log(A, "authenticated") == 0 && count_log(B, "authenticated") == 0, "neither core accepted the peer");
		check(kv(A, "ok") == 0 && kv(B, "ok") == 0 && kv(A, "bad") == 0 && kv(B, "bad") == 0, "no serial data crossed (ok A=%ld B=%ld)", kv(A, "ok"), kv(B, "ok"));
		check(kv(A, "none") > 0, "A master reads 0xFF (unplugged) and keeps running (none=%ld fr=%ld)", kv(A, "none"), kv(A, "fr"));
		check(count_msg(A, "Connection not found.") == 0 && count_msg(B, "Conexi\xc3\xb3n no encontrada.") == 0, "no second notice after the rejection");
		long fr1 = kv(B, "fr"); send_cmd(B, "RUN_MS 300"); wait_R(B, 10000);
		check(kv(B, "fr") > fr1, "B game keeps running single-player");
		dump_msgs("A", A); dump_msgs("B", B); dump_logs("A", A);
		quit_child(A); quit_child(B);
		goto done;
	}

	if (!strcmp(sc, "link_guestfirst")) {
		send_cmd(B, "GO"); check(wait_R(B, 20000), "B (guest) loaded first, host not up yet");
		usleep(800000);
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A (host) loaded 0.8 s later");
	} else {
		send_cmd(A, "GO"); check(wait_R(A, 20000), "A (%s) loaded", mode_a);
		if (!strcmp(sc, "muos_late")) {
			send_cmd(A, "RUN_MS 6000"); check(wait_R(A, 30000), "A ran 6 s alone (window 1.5 s expired, quiet retries)");
		}
		if (is_auth) {
			/* the listener is bound to local_ip only; unexpected peers are refused */
			int fd = tcp_connect("127.0.0.1", "127.0.0.1", 56400);
			check(fd < 0, "nothing listens on 127.0.0.1:56400 (socket bound to local_ip 127.0.0.2)");
			if (fd >= 0) close(fd);
			fd = tcp_connect("127.0.0.4", "127.0.0.2", 56400);
			check(fd >= 0 && wait_eof(fd, 3000), "listener on 127.0.0.2:56400 drops a peer that is not peer_ip (127.0.0.4)");
			if (fd >= 0) close(fd);
		}
		send_cmd(B, "GO"); check(wait_R(B, 20000), "B (%s) loaded", mode_b);
	}
	char cmd[64];
	long long t_link = now_ms();
	snprintf(cmd, sizeof(cmd), "RUN_OK %u %u", TARGET, manual ? 90000 : 30000);
	send_cmd(A, cmd); send_cmd(B, cmd);
	int ra = wait_R(A, 100000), rb = wait_R(B, 100000);
	printf("  [A] %s\n  [B] %s\n", A->rline, B->rline);
	check(ra && !strncmp(A->rline, "reached", 7), "A (master ROM) reached %u valid transfers", TARGET);
	check(rb && !strncmp(B->rline, "reached", 7), "B (slave ROM) reached %u valid transfers", TARGET);
	check(kv(A, "bad") == 0 && kv(B, "bad") == 0, "no corrupted/out-of-sequence byte (bad A=%ld B=%ld)", kv(A, "bad"), kv(B, "bad"));
	check(kv(A, "ringbad") == 0 && kv(B, "ringbad") == 0, "last-256 ring logs match the expected sequence (A=%ld B=%ld)", kv(A, "ringbad"), kv(B, "ringbad"));
	check(kv(A, "sumok") == 1 && kv(B, "sumok") == 1, "running byte sums match (both directions)");
	if (is_muos) {
		check(count_log(A, "listening") >= 1 && count_log(B, "connecting") >= 1, "A (lower address) listens, B (higher) connects, from muOS link info");
		check(count_msg(A, "Connection not found.") == (!strcmp(sc, "muos_late") ? 1 : 0), "A: 'Connection not found.' x%d (once per attempt series, no spam) (%d)", !strcmp(sc, "muos_late"), count_msg(A, "Connection not found."));
	}
	const char *bconn = b.lang == RETRO_LANGUAGE_SPANISH ? "Cable Link conectado." : "Cable Link connected.";
	const char *bprot = b.lang == RETRO_LANGUAGE_SPANISH ? "Protecci\xc3\xb3n Cable Link activada." : "Cable Link protection enabled.";
	const char *bunav = b.lang == RETRO_LANGUAGE_SPANISH ? "Esta funci\xc3\xb3n no est\xc3\xa1 disponible durante Cable Link." : "This function is unavailable during Cable Link.";
	const char *bend = b.lang == RETRO_LANGUAGE_SPANISH ? "Cable Link desconectado. Funciones normales restauradas." : "Cable Link disconnected. Normal controls restored.";
	const char *aend = "Cable Link disconnected. Normal controls restored.";
	if (!manual) {
		check(count_msg(A, "Cable Link connected.") == 1, "A English 'Cable Link connected.' x1 (%d)", count_msg(A, "Cable Link connected."));
		check(count_msg(B, bconn) == 1, "B '%s' x1 (%d)", bconn, count_msg(B, bconn));
		check(count_msg(A, "Cable Link protection enabled.") == 1 && count_msg(B, bprot) == 1,
		      "'Cable Link protection enabled.' shown once on each console (A=%d B=%d)", count_msg(A, "Cable Link protection enabled."), count_msg(B, bprot));
		check(count_log(A, "authenticated (pt7)") == 1 && count_log(B, "authenticated (pt7)") == 1, "both cores completed the pt7 mutual authentication");
		{
			FILE *sf = fopen(stA, "rb"); char sbuf[2048] = ""; size_t sn = sf ? fread(sbuf, 1, sizeof(sbuf) - 1, sf) : 0; if (sf) fclose(sf); sbuf[sn] = 0;
			check(sn > 0 && !strstr(sbuf, "session_key") && !strstr(sbuf, g_keyhex), "credentials are not in status.json (they come from session.json)");
			check(count_log(A, g_keyhex) == 0 && count_log(B, g_keyhex) == 0, "session key never appears in the core log");
		}
		check(count_log(A, "nodelay=1") == 1 && count_log(B, "nodelay=1") == 1, "TCP_NODELAY verified with getsockopt on both sockets");
		/* Game save (SRAM) keeps working while linked: the ROM mirrors its transfer count there */
		for (int i = 0; i < 2; i++) {
			Child *k = i ? B : A; const char *st = i ? stB : stA;
			if (!cmd_R(k, "SAVE", 10000)) { check(0, "SAVE answered"); continue; }
			long sv = kv(k, "v"); long okv = kv(k, "ok");
			(void)okv;
			char path[400]; snprintf(path, sizeof(path), "%s.d/game.sav", st);
			FILE *f = fopen(path, "rb"); unsigned char sb[8192]; size_t n = f ? fread(sb, 1, sizeof(sb), f) : 0; if (f) fclose(f);
			long fv = n >= 2 ? (sb[0] | sb[1] << 8) : -1;
			char *szp = strstr(k->rline, "size="); long sz = szp ? strtol(szp + 5, NULL, 10) : -1;
			check(sz == 8192 && n == 8192, "%c: game save is 8 KiB and was written to the save file (%ld bytes, file %zu)", i ? 'B' : 'A', sz, n);
			check(fv == sv && sv >= (long)TARGET - 2, "%c: SRAM written during the link was saved (value %ld >= %u)", i ? 'B' : 'A', fv, TARGET - 2);
		}
	}
	if (is_auth) {
		check(count_log(A, "local=127.0.0.2 peer=127.0.0.3 nodelay=1 tos=0xb8 qos=1") == 1, "A: bound to local_ip 127.0.0.2, IP_TOS 0xB8 set (qos true)");
		check(count_log(B, "local=127.0.0.3 peer=127.0.0.2 nodelay=1 tos=0x00 qos=0") == 1, "B: bound to local_ip 127.0.0.3, no TOS marking (qos false)");
		dump_logs("A", A); dump_logs("B", B);
	}

	if (!strcmp(sc, "protect")) {
		/* no FF override any more: fast forward is detected through the throttle state */
		check(cmd_R(A, "FF", 5000) && kv(A, "set") == 0 && kv(A, "rel") == 0, "A: no fast-forward override is requested (set=%ld rel=%ld)", kv(A, "set"), kv(A, "rel"));
		check(cmd_R(B, "FF", 5000) && kv(B, "set") == 0 && kv(B, "rel") == 0, "B: no fast-forward override is requested");
		/* each game-altering frontend function ends the link (both sides), then works */
		static const struct { int onB; const char *cmd; const char *what; } fns[5] = {
			{ 0, "SER", "retro_serialize (save state)" }, { 0, "UNSER", "retro_unserialize (load state)" },
			{ 1, "CHEAT", "retro_cheat_set" }, { 0, "CHEATRESET", "retro_cheat_reset" }, { 1, "RESET", "retro_reset" } };
		for (int i = 0; i < 5; i++) {
			Child *X = fns[i].onB ? B : A, *Y = fns[i].onB ? A : B;
			const char *xn = fns[i].onB ? "B" : "A";
			snap(A, "A"); snap(B, "B");
			long okX = kv(X, "ok");
			long okA0 = 0, okB0 = 0; (void)okA0; (void)okB0;
			int r = cmd_R(X, fns[i].cmd, 20000);
			if (!strcmp(fns[i].cmd, "SER")) check(r && kv(X, "ret") == 1 && kv(X, "size") > 1000, "%s: %s succeeds and ends the link", xn, fns[i].what);
			else if (!strcmp(fns[i].cmd, "UNSER")) check(r && kv(X, "ret") == 1, "%s: %s succeeds and ends the link", xn, fns[i].what);
			else if (!strcmp(fns[i].cmd, "CHEAT")) check(r && kv(X, "wr") == 0x42, "%s: %s works (WRAM C300 = 0x42) and ends the link", xn, fns[i].what);
			else if (!strcmp(fns[i].cmd, "RESET")) check(r && kv(X, "ok") < okX, "%s: %s works (transfer count %ld -> %ld) and ends the link", xn, fns[i].what, okX, kv(X, "ok"));
			else check(r, "%s: %s accepted and ends the link", xn, fns[i].what);
			send_cmd(A, "RUN_MS 500"); wait_R(A, 10000);
			long frA1 = kv(A, "fr"), okA1 = kv(A, "ok");
			send_cmd(B, "RUN_MS 500"); wait_R(B, 10000);
			long frB1 = kv(B, "fr"), okB1 = kv(B, "ok");
			check(count_msg(A, aend) == i + 1 && count_msg(B, bend) == i + 1, "%s: link ended on BOTH consoles with the restored-controls notice (A=%d '%s', B=%d)", fns[i].what, count_msg(A, aend), aend, count_msg(B, bend));
			(void)Y;
			send_cmd(A, "RUN_MS 400"); wait_R(A, 10000);
			send_cmd(B, "RUN_MS 400"); wait_R(B, 10000);
			check(kv(A, "ok") == okA1 && kv(B, "ok") == okB1, "%s: no transfers after the end, no silent relink (A ok %ld, B ok %ld)", fns[i].what, okA1, okB1);
			check(kv(A, "fr") > frA1 && kv(B, "fr") > frB1, "%s: both games keep running single-player (fr A %ld->%ld, B %ld->%ld)", fns[i].what, frA1, kv(A, "fr"), frB1, kv(B, "fr"));
			check(cmd_R(A, "FF", 5000) && kv(A, "set") == 0 && kv(A, "rel") == 0, "%s: still no FF override calls", fns[i].what);
			if (i == 4) break;
			/* idle > 3 s (notice rate limit), then link again by re-selecting the mode */
			send_cmd(A, "RUN_MS 3300"); send_cmd(B, "RUN_MS 3300");
			wait_R(A, 30000); wait_R(B, 30000);
			if (!strcmp(fns[i].cmd, "UNSER")) { /* A was rolled back to an old state: restart both games so the test ROMs stay in step */
				cmd_R(A, "RESET", 10000); cmd_R(B, "RESET", 10000);
			}
			send_cmd(A, "RESELECT"); send_cmd(B, "RESELECT");
			check(wait_R(A, 20000) && wait_R(B, 20000), "re-selected Direct Link Auto on both");
			snap(A, "A"); snap(B, "B");
			snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", kv(A, "ok") + 60); send_cmd(A, cmd);
			snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", kv(B, "ok") + 60); send_cmd(B, cmd);
			check(wait_R(A, 40000) && !strncmp(A->rline, "reached", 7) && wait_R(B, 40000) && !strncmp(B->rline, "reached", 7), "link works again after re-selection (+60)");
		}
		/* in-game saves are untouched: SRAM written during the links survived the reset */
		cmd_R(A, "SAVE", 10000); long svA = kv(A, "v");
		cmd_R(B, "SAVE", 10000); long svB = kv(B, "v");
		check(svA >= 60 && svB >= 60, "SRAM kept the transfers made during the links (A=%ld B=%ld)", svA, svB);
		dump_msgs("A", A); dump_msgs("B", B);
		quit_child(A); quit_child(B);
		goto done;
	}

	if (!strcmp(sc, "throttle")) {
		static const struct { unsigned mode; const char *name; } modes[4] = {
			{ RETRO_THROTTLE_FRAME_STEPPING, "frame stepping" }, { RETRO_THROTTLE_FAST_FORWARD, "fast-forward" },
			{ RETRO_THROTTLE_REWINDING, "rewinding" }, { RETRO_THROTTLE_SLOW_MOTION, "slow motion" } };
		for (int i = 0; i < 4; i++) {
			snap(A, "A"); long okPre = kv(A, "ok");
			snprintf(cmd, sizeof(cmd), "THROTTLE %u", modes[i].mode); cmd_R(A, cmd, 5000);
			send_cmd(A, "RUN_MS 500"); wait_R(A, 10000);
			long okE = kv(A, "ok");
			send_cmd(B, "RUN_MS 500"); wait_R(B, 10000);
			check(count_msg(A, aend) == i + 1 && count_msg(B, aend) == i + 1, "%s: link ended on both consoles with the restored-controls notice (A=%d B=%d)", modes[i].name, count_msg(A, aend), count_msg(B, aend));
			{ char why[80]; snprintf(why, sizeof(why), "closed: %s on this console", modes[i].name);
			  check(count_log(A, why) == 1, "%s: A log names the close reason ('%s')", modes[i].name, why); }
			check(cmd_R(A, "FF", 5000) && kv(A, "rel") == 0 && kv(A, "set") == 0, "%s: no FF override involved (set=%ld rel=%ld)", modes[i].name, kv(A, "set"), kv(A, "rel"));
			cmd_R(A, "THROTTLE 0", 5000);
			/* idle > 3 s: no relink by itself; also lets the 3 s notice rate limit expire */
			send_cmd(A, "RUN_MS 3300"); send_cmd(B, "RUN_MS 3300");
			wait_R(A, 30000); wait_R(B, 30000);
			long okA1 = kv(A, "ok"), okB1 = kv(B, "ok");
			check(okA1 == okE && okB1 >= okPre && labs(okA1 - okB1) <= 3, "%s: counters frozen for 3.3 s, no automatic relink (A ok %ld -> %ld, B %ld)", modes[i].name, okE, okA1, okB1);
			if (i == 3) break;
			send_cmd(A, "RESELECT"); send_cmd(B, "RESELECT");
			check(wait_R(A, 20000) && wait_R(B, 20000), "re-selected Direct Link Auto on both");
			snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", okA1 + 60); send_cmd(A, cmd);
			snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", okB1 + 60); send_cmd(B, cmd);
			check(wait_R(A, 40000) && !strncmp(A->rline, "reached", 7) && wait_R(B, 40000) && !strncmp(B->rline, "reached", 7), "link works again after re-selection (+60)");
		}
		quit_child(A); quit_child(B);
		goto done;
	}

	if (!strcmp(sc, "stall")) {
		snap(A, "A"); snap(B, "B");
		long okA0 = kv(A, "ok"), okB0 = kv(B, "ok");
		/* B opens its "menu" for 1 s; A keeps running */
		send_cmd(B, "STALL 1000");
		send_cmd(A, "RUN_MS 1500");
		check(wait_R(B, 10000), "B resumed after 1 s without retro_run");
		check(wait_R(A, 20000), "A kept running 1.5 s during/after B's stall");
		printf("  [A] %s\n", A->rline);
		long fA = kv(A, "fr"), noneA = kv(A, "none");
		send_cmd(B, "RUN_MS 800"); check(wait_R(B, 10000), "B ran 0.8 s after resuming");
		long fB = kv(B, "fr");
		check(count_msg(A, aend) == 1, "A (English) '%s' x1 (%d)", aend, count_msg(A, aend));
		check(count_msg(B, bend) == 1, "B (Spanish) '%s' x1 (%d)", bend, count_msg(B, bend));
		check(count_log(B, "closed: this console's frontend stopped running the game") == 1, "B log: close reason 'frontend stopped running the game > 400 ms (menu or pause)'");
		check(count_log(A, "closed: the other console closed the link") == 1, "A log: close reason 'the other console closed the link'");
		check(cmd_R(A, "FF", 5000) && kv(A, "set") == 0 && kv(A, "rel") == 0, "A: no FF override calls");
		/* no automatic reconnect: counters frozen */
		send_cmd(A, "RUN_MS 1500"); wait_R(A, 20000);
		send_cmd(B, "RUN_MS 1500"); wait_R(B, 20000);
		long okA1 = kv(A, "ok"), okB1 = kv(B, "ok");
		printf("  ok A %ld->%ld  B %ld->%ld\n", okA0, okA1, okB0, okB1);
		long okA2, okB2;
		send_cmd(A, "RUN_MS 800"); wait_R(A, 20000); okA2 = kv(A, "ok");
		send_cmd(B, "RUN_MS 800"); wait_R(B, 20000); okB2 = kv(B, "ok");
		check(okA2 == okA1 && okB2 == okB1, "no automatic reconnect: counters frozen (A %ld, B %ld)", okA2, okB2);
		check(kv(A, "none") > noneA, "A master still runs and now reads 0xFF (none %ld -> %ld)", noneA, kv(A, "none"));
		check(kv(A, "fr") > fA, "A game frame counter advances (%ld -> %ld)", fA, kv(A, "fr"));
		long frB1 = kv(B, "fr");
		send_cmd(B, "RUN_MS 300"); wait_R(B, 20000);
		check(kv(B, "fr") > frB1 && frB1 > fB - 1, "B (slave) game keeps running (spin counter %ld -> %ld)", frB1, kv(B, "fr"));
		check(count_msg(A, "Cable Link connected.") == 1 && count_msg(B, bconn) == 1, "no second 'connected' before re-selection");
		/* re-select Direct Link Auto on both */
		send_cmd(A, "RESELECT"); send_cmd(B, "RESELECT");
		check(wait_R(A, 20000) && wait_R(B, 20000), "both re-selected Direct Link Auto");
		snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", okA2 + 150);
		send_cmd(A, cmd);
		snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", okB2 + 150);
		send_cmd(B, cmd);
		ra = wait_R(A, 40000); printf("  [A] %s\n", A->rline);
		check(ra && !strncmp(A->rline, "reached", 7), "A: link works again after re-selection (+150 transfers)");
		rb = wait_R(B, 40000); printf("  [B] %s\n", B->rline);
		check(rb && !strncmp(B->rline, "reached", 7), "B: link works again after re-selection (+150 transfers)");
		check(kv(A, "bad") + kv(B, "bad") <= 2, "re-sync glitches limited (bad A=%ld B=%ld)", kv(A, "bad"), kv(B, "bad"));
		check(count_msg(A, "Cable Link connected.") == 2 && count_msg(B, bconn) == 2, "second 'connected' message appears after re-selection");
		check(count_log(A, "authenticated (pt7)") == 2, "the re-selected link authenticated again with the same session credentials");
	}
	(void)t_link; (void)bunav;
	if (!strcmp(sc, "link")) {
		/* GB_OLD=A|B: that console runs a v0.8.0 core (GB_CORE_B, or the core argument for A) */
		const char *old = getenv("GB_OLD") ? getenv("GB_OLD") : "";
		Child *N = !strcmp(old, "A") ? B : A;               /* a v0.8.1 console */
		const char *nrom = N == A ? "link_master.gb" : "link_slave.gb";
		char want[120];
		/* identity exchange finishes within 6 s; stats every 1 s in this scenario */
		send_cmd(A, *old ? "RUN_MS 7000" : "RUN_MS 2500"); send_cmd(B, *old ? "RUN_MS 7000" : "RUN_MS 2500");
		wait_R(A, 30000); wait_R(B, 30000);
		/* the version in the identity is the app version the core was built for: not pinned here */
		snprintf(want, sizeof(want), "rom=%s size=", nrom);
		check(count_log(N, "identity, this console: core=gambatte-pt") == 1 && count_log(N, want) == 1,
		      "%s logged its own identity at connect", N == A ? "A" : "B");
		check(count_log(N, "stats: up ") >= 1, "periodic stats line while linked (%d)", count_log(N, "stats: up "));
		check(count_log(N, "options, this console: ") == 1, "link options logged");
		if (*old) {
			check(count_log(N, "identity of the other console not received") == 1, "v0.8.1 console next to a v0.8.0 core (%s): identity 'not received', link unaffected", old);
			check(count_msg(N, "different game") == 0, "no different-game notice without an identity");
		} else {
			check(count_log(A, "identity, other console: core=gambatte-pt") == 1 && count_log(A, "rom=link_slave.gb size=") == 1 &&
			      count_log(B, "identity, other console: core=gambatte-pt") == 1 && count_log(B, "rom=link_master.gb size=") == 1,
			      "both consoles logged the other's identity");
			check(count_log(A, "WARNING: the other console is running a different game: link_slave.gb") == 1, "A log: different-game warning");
			check(count_msg(A, "The other console is running a different game: link_slave.gb") == 1 &&
			      count_msg(B, "The other console is running a different game: link_master.gb") == 1, "on-screen notice on both: 'The other console is running a different game: <name>'");
			/* PC benchmark: solo vs linked per-frame cost + 1.25x slow peer (21ms + 8ms jitter) */
			char stS[340], dS[320];
			snprintf(dS, sizeof(dS), "%s/status-%s-%s-S", logdir, sc, tag); mkdir(dS, 0700);
			snprintf(stS, sizeof(stS), "%s/status.json", dS);
			Cfg cs = a; cs.name = "S"; cs.statuspath = stS; cs.mode = "off"; cs.keyhex = NULL; cs.sidhex = NULL;
			Child *S = spawn(&cs, logp);
			send_cmd(S, "GO"); wait_R(S, 15000);
			cmd_R(S, "BENCH 1", 5000);
			send_cmd(S, "RUN_MS 300"); wait_R(S, 15000);
			cmd_R(S, "STATS", 5000);
			double solo_us = 0.0;
			{ const char *p = strstr(S->rline, "solo_us="); if (p) solo_us = strtod(p + 8, NULL); }
			quit_child(S);
			cmd_R(A, "BENCH 2", 5000); cmd_R(B, "BENCH 2", 5000);
			send_cmd(A, "RUN_MS 600"); send_cmd(B, "RUN_MS 600");
			wait_R(A, 15000); wait_R(B, 15000);
			cmd_R(A, "STATS", 5000);
			double link_us_a = 0.0, link_us_b = 0.0;
			{ const char *p = strstr(A->rline, "link_us="); if (p) link_us_a = strtod(p + 8, NULL); }
			cmd_R(B, "STATS", 5000);
			{ const char *p = strstr(B->rline, "link_us="); if (p) link_us_b = strtod(p + 8, NULL); }
			double link_us = 0.5 * (link_us_a + link_us_b);
			printf("RESULT gambatte_bench=PASS solo_us=%.1f linked_us=%.1f link_overhead_us=%.1f\n",
			       solo_us, link_us, link_us - solo_us);
			/* 1.25x slow peer (21ms + 8ms jitter) */
			snap(A, "A"); snap(B, "B");
			long ok_a0 = kv(A, "ok"), ok_b0 = kv(B, "ok");
			cmd_R(A, "BENCH 2", 5000); cmd_R(B, "BENCH 2", 5000);
			cmd_R(A, "SLOW 16742 0 0", 5000); cmd_R(B, "SLOW 0 21 8", 5000);
			send_cmd(A, "RUN_MS 1800"); send_cmd(B, "RUN_MS 1800");
			wait_R(A, 20000); wait_R(B, 20000);
			cmd_R(A, "SLOW 0 0 0", 5000); cmd_R(B, "SLOW 0 0 0", 5000);
			snap(A, "A"); snap(B, "B");
			long ok_a1 = kv(A, "ok"), ok_b1 = kv(B, "ok"), bad_a = kv(A, "bad"), bad_b = kv(B, "bad");
			cmd_R(A, "STATS", 5000); long st_a = kv(A, "stalls");
			cmd_R(B, "STATS", 5000); long st_b = kv(B, "stalls");
			int slow_ok = (bad_a == 0 && bad_b == 0 && ok_a1 > ok_a0 + 20 && labs(ok_a1 - ok_b1) <= 3 && st_a > 0);
			check(slow_ok, "slow peer (21ms+8ms jitter): lossless lockstep (ok A %ld->%ld B %ld->%ld stalls A=%ld B=%ld bad=%ld)",
			      ok_a0, ok_a1, ok_b0, ok_b1, st_a, st_b, bad_a + bad_b);
			printf("RESULT gambatte_slow=%s slow_ms=21 jitter_ms=8 stalls_a=%ld stalls_b=%ld ok_a=%ld ok_b=%ld bad=%ld\n",
			       slow_ok ? "PASS" : "FAIL", st_a, st_b, ok_a1 - ok_a0, ok_b1 - ok_b0, bad_a + bad_b);
			fflush(stdout);
		}
	}
	snap(A, "A"); snap(B, "B");
	check(labs(kv(A, "ok") - kv(B, "ok")) <= 3, "transfer counts agree on both consoles (A=%ld B=%ld)", kv(A, "ok"), kv(B, "ok"));
	dump_msgs("A", A); dump_msgs("B", B);
	quit_child(A); usleep(300000); quit_child(B);
	if (!strcmp(sc, "link")) {
		const char *old = getenv("GB_OLD") ? getenv("GB_OLD") : "";
		if (strcmp(old, "A"))
			check(count_log(A, "closed: content unloaded (game closed on this console)") == 1, "A log: close reason 'content unloaded'");
		if (strcmp(old, "B"))
			check(count_log(B, "closed: the other console closed the link") == 1, "B log: close reason 'the other console closed the link'");
		dump_logs("A", A); dump_logs("B", B);
	}
done:
	printf("== %s (%s): %d passed, %d failed\n", sc, tag, g_pass, g_fail);
	return g_fail ? 1 : 0;
}
