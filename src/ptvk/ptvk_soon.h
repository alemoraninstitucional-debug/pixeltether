/* A picture shown in the call it was made in. Part of ptvk.c.
 *
 * A picture was handed over one call after the one it was drawn in at the earliest (see refresh), so that the processor and the
 * GPU work at the same time. That is what a game needs that takes all the time there is, and one frame of delay for every other.
 * So where the emulator is done early, the GPU has until seven tenths of the frame to finish: if it does, the picture is shown at
 * once. The rest is the frontend's, to put it on the screen. A game whose pictures come too late for that is left alone, and
 * asked again after a while, ever more seldom: to change between the two ways costs a picture shown twice or not at all.
 * Not while the emulator runs ahead (ptvk_ahead.h), nor while the frontend is in a hurry (fast forward). */
enum { SOON_PICS = 120, SOON_MISS = 2, SOON_AGAIN = 240, SOON_SELDOM = 7200, SOON_HURRY = 8 };
static double M_field = 1e3 / 60;	/* ms from one frame to the next */
static struct {
	bool off, on, test;
	unsigned pics, missed, wait, again, hurry, good;
	double start;
	unsigned long shown, late;	/* for the report */
} N;

static void soon_begin(void)
{
	const char *t = getenv("PTVK_TEST_SOON");
	memset(&N, 0, sizeof N);
	N.off = t && *t == '0';
	N.test = t && *t == '1';
	N.on = true;
	N.again = SOON_AGAIN;
}
/* a frame begins, on the frontend's thread */
static void soon_frame(void)
{
	double t = now_ms();
	N.hurry = t - N.start < M_field * .7 ? N.hurry + 1 : 0;
	N.start = t;
}
/* a picture was made: until when it may be waited for; 0: not at all */
static double soon_until(void)
{
	if (N.off || on_thread() || A.most || (N.hurry >= SOON_HURRY && !N.test))
		return 0;
	if (!N.on) {
		if (N.wait && --N.wait)
			return 0;
		N.on = true;
		N.pics = N.missed = N.good = 0;
	}
	return N.start + M_field * .7;
}
static void soon_was(bool there, double from)
{
	double t = now_ms() - from;
	A.waited += t;		/* not work of ours */
	if (M.on)
		M.gpu += t;
	N.shown += there;
	N.late += !there;
	N.missed += !there;
	if (N.missed >= SOON_MISS) {
		N.on = false;
		N.wait = N.again;
		N.again = N.again * 2 < SOON_SELDOM ? N.again * 2 : SOON_SELDOM;
	} else if (++N.pics >= SOON_PICS) {
		N.pics = N.missed = 0;
		if (++N.good >= 10)
			N.again = SOON_AGAIN;
	}
}
