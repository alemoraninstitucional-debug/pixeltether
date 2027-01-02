/* Slow frames evened out. Part of ptvk.c.
 *
 * A game's work comes in lumps: a picture's worth in one frame, then little in the next two. A frontend waits for the screen
 * after each frame, so a frame that takes too long is lost for good, however short the ones after it are: a game that needs
 * 14 ms a frame on average, of 16.7, ran at 85 % speed. Here the emulator goes a few frames ahead, on a thread of its own,
 * and the frontend gets frames that are ready. What is drawn and played is the same; the controls take effect as many frames
 * later, so this is done only while there are slow frames, and never while linked, where each frame is to be the other's.
 *
 * The rest of the core does not know: only what goes to the frontend and comes from it passes through here. At any time one
 * thread at most is in the emulator: every call of the frontend's that goes there waits for the frame in the making (park). */
#include <fenv.h>

enum { AHEAD_MOST = 3, AHEAD_FRAMES = AHEAD_MOST + 2, AHEAD_BUFS = AHEAD_MOST + 3,
	AHEAD_WINDOW = 60, AHEAD_SLOW = 2, AHEAD_CALM = 15, AHEAD_EASY = 2 };	/* frames; slow ones in them that are too many; windows
				 * without any, for one frame less ahead; windows that would have had none anyway, for none ahead */
struct ahead_frame {
	int buf;	/* the picture; -1: the one before again */
	bool refreshed;
	unsigned w, h;
	size_t pitch;
	int16_t *sound;
	size_t n, room;	/* pairs */
};
static struct {
	bool on;		/* there may be frames ahead, in this game */
	bool runs, ends, busy, go;
	bool holds;		/* the thread has the GL context */
	pthread_t thread;
	pthread_mutex_t lock;
	pthread_cond_t cond;
	unsigned most;		/* frames ahead: 0 to 3 */
	unsigned made, taken;	/* frames, ever */
	struct ahead_frame f[AHEAD_FRAMES];
	struct { void *p; size_t size; } buf[AHEAD_BUFS];
	int held;		/* what the frontend had last: it may look at it again */
	unsigned straight;	/* frames to go without, after a call that wants the emulator where the screen is */
	/* a question to the frontend, which may be asked on its own thread only */
	unsigned ask;
	void *ask_data;
	bool asked, answer, updated;
	/* the controllers, as they were when the frontend last ran us */
	uint32_t want[4][8][3];
	int16_t now[4][8][3][32], pad[4][8][3][32];
	bool other_input;	/* a mouse or the like: there is no asking for it ahead of time */
	uint16_t rumble[4][2], rumbled[4][2];
	retro_set_rumble_state_t set_rumble;
	fenv_t fenv;		/* the rounding the game has set goes where the game goes */
	pthread_t last;
	bool ran;
	unsigned n, slow, calm, easy;
	unsigned heavy;		/* frames of the window that took the thread too long: slow ones, were they not made ahead */
	double field;
	unsigned long total, evened;	/* for the report */
	double waited;		/* ms the frontend kept us in a frame: its sound is full, or the screen is not ready */
	unsigned force;		/* tests: always so many */
} A = { .lock = PTHREAD_MUTEX_INITIALIZER, .cond = PTHREAD_COND_INITIALIZER, .held = -1 };

static retro_audio_sample_t fe_sample;
static retro_audio_sample_batch_t fe_batch;
static retro_environment_t env;
static retro_video_refresh_t video;
static void one_frame(void);
/* OpenGL: the frontend finds its own context when it is called, and the thread lets go of ours (ptvk_gl.h) */
#ifdef PTVK_OWN_GL
static void gl_out(void);
static void gl_in(void);
static void gl_release(void);
#else
#define gl_out()
#define gl_in()
#define gl_release()
#endif
static double now_ms(void);
static void sound_waited(double ms);

static void soon_frame(void);
static bool on_thread(void) { return A.runs && pthread_equal(pthread_self(), A.thread); }

/* ---- what the emulator hands out */
static void out_video(const void *data, unsigned w, unsigned h, size_t pitch)
{
	struct ahead_frame *f;
	unsigned i, k;
	size_t size;
	if (!on_thread()) {
		double t;
		gl_out();
		t = now_ms();
		video(data, w, h, pitch);
		A.waited += now_ms() - t;
		gl_in();
		return;
	}
	f = &A.f[A.made % AHEAD_FRAMES];
	f->refreshed = true;
	f->w = w;
	f->h = h;
	f->pitch = pitch;
	if (!data || !h)
		return;
	size = pitch * (h - 1) + (size_t)w * 4;	/* the last row ends where the picture does */
	if (f->buf < 0) {
		pthread_mutex_lock(&A.lock);
		for (i = 0; i < AHEAD_BUFS; i++) {
			bool used = (int)i == A.held;
			for (k = A.taken; k != A.made; k++)
				used |= A.f[k % AHEAD_FRAMES].buf == (int)i;
			if (!used)
				break;
		}
		pthread_mutex_unlock(&A.lock);
		if (i == AHEAD_BUFS)
			return;
		if (A.buf[i].size < size) {
			free(A.buf[i].p);
			A.buf[i].p = malloc(size);
			A.buf[i].size = A.buf[i].p ? size : 0;
			if (!A.buf[i].p)
				return;
		}
		f->buf = (int)i;
	} else if (A.buf[f->buf].size < size)
		return;
	memcpy(A.buf[f->buf].p, data, size);
}
static size_t out_batch(const int16_t *d, size_t n)
{
	struct ahead_frame *f = &A.f[A.made % AHEAD_FRAMES];
	if (!on_thread()) {
		double t = now_ms();
		if (fe_batch)
			n = fe_batch(d, n);
		A.waited += t = now_ms() - t;
		sound_waited(t);
		return n;
	}
	if (f->n + n > f->room) {
		size_t room = (f->n + n) * 2;
		int16_t *p = realloc(f->sound, room * 2 * sizeof *p);
		if (!p)
			return n;
		f->sound = p;
		f->room = room;
	}
	memcpy(f->sound + f->n * 2, d, n * 2 * sizeof *d);
	f->n += n;
	return n;
}
static void out_sample(int16_t l, int16_t r)
{
	int16_t s[2] = { l, r };
	if (on_thread())
		out_batch(s, 1);
	else if (fe_sample)
		fe_sample(l, r);
}
static bool out_rumble(unsigned port, enum retro_rumble_effect e, uint16_t v)
{
	if (!on_thread())
		return A.set_rumble && A.set_rumble(port, e, v);
	if (port < 4 && (unsigned)e < 2)
		A.rumble[port][e] = v;
	return true;
}
static int16_t ahead_input(unsigned port, unsigned dev, unsigned idx, unsigned k)
{
	if (port >= 4 || dev >= 8 || idx >= 3 || k >= 32) {
		A.other_input = true;
		return 0;
	}
	A.want[port][dev][idx] |= 1u << k;
	return A.pad[port][dev][idx][k];
}
/* Many a frame, and nothing that draws: the OpenGL context stays. Giving it up ends the picture the GPU is in the middle of. */
static bool draws_nothing(unsigned cmd)
{
	switch (cmd) {
	case RETRO_ENVIRONMENT_GET_VARIABLE:
	case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
	case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
	case RETRO_ENVIRONMENT_GET_FASTFORWARDING:
	case RETRO_ENVIRONMENT_GET_THROTTLE_STATE:
	case RETRO_ENVIRONMENT_GET_TARGET_REFRESH_RATE:
	case RETRO_ENVIRONMENT_GET_INPUT_BITMASKS:
	case RETRO_ENVIRONMENT_GET_CAN_DUPE:
	case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
	case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
	case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
		return true;
	}
	return false;
}
/* All that the emulator asks the frontend goes through here */
static bool ask_env(unsigned cmd, void *data)
{
	bool r;
	if (!on_thread()) {
		if (cmd == RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE && A.updated && data) {
			A.updated = false;
			*(bool *)data = true;
			return true;
		}
		if (draws_nothing(cmd))
			r = env(cmd, data);
		else {
			gl_out();
			r = env(cmd, data);
			gl_in();
		}
		if (cmd == RETRO_ENVIRONMENT_GET_RUMBLE_INTERFACE && r && data) {
			A.set_rumble = ((struct retro_rumble_interface *)data)->set_rumble_state;
			((struct retro_rumble_interface *)data)->set_rumble_state = out_rumble;
		}
		return r;
	}
	if (cmd == RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE) {	/* (ahead_run has asked: options change in a frame made at once) */
		*(bool *)data = false;
		return true;
	}
	if (cmd == RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE)	/* (the same) */
		return false;
	pthread_mutex_lock(&A.lock);
	A.ask = cmd;
	A.ask_data = data;
	A.asked = true;
	pthread_cond_broadcast(&A.cond);
	while (A.asked)
		pthread_cond_wait(&A.cond, &A.lock);
	r = A.answer;
	pthread_mutex_unlock(&A.lock);
	return r;
}

/* ---- the thread */
static void run_here(void)
{
	pthread_t me = pthread_self();
	if (A.ran && !pthread_equal(me, A.last))
		fesetenv(&A.fenv);
	one_frame();
	fegetenv(&A.fenv);
	A.last = me;
	A.ran = true;
}
static void *ahead_thread(void *x)
{
	(void)x;
	pthread_mutex_lock(&A.lock);
	for (;;) {
		struct ahead_frame *f;
		double t;
		while (!A.ends && !(A.go && A.made - A.taken < A.most)) {
			if (A.holds && !A.go) {
				gl_release();
				A.holds = false;
				pthread_cond_broadcast(&A.cond);
			}
			pthread_cond_wait(&A.cond, &A.lock);
		}
		if (A.ends)
			break;
		A.busy = A.holds = true;
		f = &A.f[A.made % AHEAD_FRAMES];
		f->buf = -1;
		f->refreshed = false;
		f->n = 0;
		memcpy(A.pad, A.now, sizeof A.pad);
		pthread_mutex_unlock(&A.lock);
		t = now_ms();
		run_here();
		t = now_ms() - t;
		pthread_mutex_lock(&A.lock);
		A.heavy += t > A.field * .8;
		A.made++;
		A.busy = false;
		pthread_cond_broadcast(&A.cond);
	}
	pthread_mutex_unlock(&A.lock);
	return NULL;
}
/* (with the lock) the frontend's thread waits, and answers what is asked meanwhile */
static void ahead_wait(void)
{
	if (A.asked) {
		unsigned cmd = A.ask;
		void *data = A.ask_data;
		bool r;
		pthread_mutex_unlock(&A.lock);
		r = env(cmd, data);
		pthread_mutex_lock(&A.lock);
		A.answer = r;
		A.asked = false;
		pthread_cond_broadcast(&A.cond);
	} else
		pthread_cond_wait(&A.cond, &A.lock);
}
/* Nobody is in the emulator from here to the next retro_run */
static void park(void)
{
	if (!A.runs || on_thread())
		return;
	pthread_mutex_lock(&A.lock);
	A.go = false;
	pthread_cond_broadcast(&A.cond);
	while (A.busy || A.holds)
		ahead_wait();
	pthread_mutex_unlock(&A.lock);
}
/* and what was made ahead is of another time */
static void park_and_forget(void)
{
	park();
	A.taken = A.made;
}
/* for a while the emulator is to be where the screen is */
static void park_and_stay(void)
{
	park();
	if (A.on)
		A.straight = 300;
}
static void ahead_level(unsigned most)
{
	A.most = most;
	A.n = A.slow = A.calm = A.easy = A.heavy = 0;
}
static void ahead_begin(bool may)
{
	const char *force = getenv("PTVK_TEST_AHEAD");
	A.on = may && sysconf(_SC_NPROCESSORS_ONLN) > 1;
	A.force = force ? (unsigned)atoi(force) : 0;
	A.made = A.taken = 0;
	A.held = -1;
	A.straight = 0;
	A.other_input = A.ran = A.updated = false;
	A.total = A.evened = 0;
	memset(A.want, 0, sizeof A.want);
	ahead_level(0);
}
static void ahead_end(void)
{
	unsigned i;
	if (A.runs) {
		park();
		pthread_mutex_lock(&A.lock);
		A.ends = true;
		pthread_cond_broadcast(&A.cond);
		pthread_mutex_unlock(&A.lock);
		pthread_join(A.thread, NULL);
		A.runs = A.ends = false;
	}
	A.on = false;
	A.held = -1;
	for (i = 0; i < AHEAD_BUFS; i++) {
		free(A.buf[i].p);
		A.buf[i].p = NULL;
		A.buf[i].size = 0;
	}
	for (i = 0; i < AHEAD_FRAMES; i++) {
		free(A.f[i].sound);
		memset(&A.f[i], 0, sizeof A.f[i]);
	}
}
static void set_env(retro_environment_t e) { env = e; }
static bool ahead_start(void)
{
	pthread_attr_t a;
	if (A.runs)
		return true;
	pthread_attr_init(&a);
	pthread_attr_setstacksize(&a, 8 << 20);
	A.go = A.busy = A.asked = A.holds = false;
	pthread_mutex_lock(&A.lock);	/* it looks at A.thread only after this */
	A.runs = !pthread_create(&A.thread, &a, ahead_thread, NULL);
	pthread_mutex_unlock(&A.lock);
	pthread_attr_destroy(&a);
	if (!A.runs)
		A.on = false;
	return A.runs;
}
/* one more frame was asked for; slow: it was not there in time */
static void ahead_count(bool slow)
{
	A.total++;
	A.evened += A.most > 0;
	A.slow += slow;
	if (++A.n < AHEAD_WINDOW)
		return;
	pthread_mutex_lock(&A.lock);
	A.calm = A.slow ? 0 : A.calm + 1;
	A.easy = A.heavy < AHEAD_SLOW ? A.easy + 1 : 0;
	A.heavy = 0;
	pthread_mutex_unlock(&A.lock);
	if (A.force)
		A.most = A.force;
	else if (A.slow >= AHEAD_SLOW && A.most < AHEAD_MOST)
		ahead_level(A.most + 1);
	else if (A.most && A.easy >= AHEAD_EASY)	/* the heavy part of the game is over: the controls at once again */
		ahead_level(0);
	else if (A.most > 1 && A.calm >= AHEAD_CALM)
		ahead_level(A.most - 1);
	A.n = A.slow = 0;
}
static void give(struct ahead_frame *f)
{
	unsigned p, e;
	if (f->refreshed) {
		if (f->buf >= 0)
			A.held = f->buf;	/* (before it is taken: nobody writes over it) */
		video(f->buf >= 0 ? A.buf[f->buf].p : NULL, f->w, f->h, f->pitch);
	}
	if (f->n && fe_batch) {
		size_t at = 0, r;
		while (at < f->n && (r = fe_batch(f->sound + at * 2, f->n - at)) > 0)
			at += r;
	}
	for (p = 0; p < 4; p++)
		for (e = 0; e < 2; e++)
			if (A.set_rumble && A.rumble[p][e] != A.rumbled[p][e])
				A.set_rumble(p, (enum retro_rumble_effect)e, A.rumbled[p][e] = A.rumble[p][e]);
}
/* retro_run */
static void ahead_run(double field)
{
	const char *linked = getenv("PT_LINKED");
	struct ahead_frame *f = NULL;
	int shown = RETRO_AV_ENABLE_VIDEO | RETRO_AV_ENABLE_AUDIO;
	bool straight, new_options = false, late = false;
	unsigned p, d, i, k;
	double t;

	A.field = field;
	soon_frame();
	if (!A.on) {
		one_frame();
		return;
	}
	if (linked && *linked == '1') {
		park_and_forget();
		ahead_level(0);
		run_here();
		return;
	}
	if (A.straight)
		A.straight--;
	if (A.most && env(RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE, &new_options) && new_options)
		A.updated = true;
	if (A.most && env(RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE, &shown) && (shown & 3) != 3)
		A.straight = 300;	/* a frame nobody sees: the frontend is going back and forth by itself */
	straight = !A.most || A.straight || A.updated || A.other_input;
	if (straight || !ahead_start()) {
		park();
		if (A.made != A.taken) {	/* what is made is shown first */
			f = &A.f[A.taken % AHEAD_FRAMES];
			give(f);
			A.taken++;
			return;
		}
		A.waited = 0;
		t = now_ms();
		run_here();
		/* Our own work. A frontend that waits for its sound or the screen inside our calls makes each frame last a whole
		 * field: that is not slow, and going ahead for it only made the controls late. (The rest is the frontend's part.) */
		if (!A.straight)
			ahead_count(now_ms() - t - A.waited > field * .8);
		return;
	}
	if (fe_poll)
		fe_poll();
	pthread_mutex_lock(&A.lock);
	for (p = 0; p < 4; p++)
		for (d = 0; d < 8; d++)
			for (i = 0; i < 3; i++)
				if (A.want[p][d][i])
					for (k = 0; k < 32; k++)
						if (A.want[p][d][i] >> k & 1)
							A.now[p][d][i][k] = fe_input ? fe_input(p, d, i, k == 31 ? RETRO_DEVICE_ID_JOYPAD_MASK : k) : 0;
	A.go = true;
	pthread_cond_broadcast(&A.cond);
	t = now_ms();
	while (A.made == A.taken)
		ahead_wait();
	late = now_ms() - t > field / 2;
	f = &A.f[A.taken % AHEAD_FRAMES];
	pthread_mutex_unlock(&A.lock);
	give(f);
	pthread_mutex_lock(&A.lock);
	A.taken++;
	pthread_cond_broadcast(&A.cond);
	pthread_mutex_unlock(&A.lock);
	ahead_count(late);
}
