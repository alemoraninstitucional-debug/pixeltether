/* ptvk: the PixelTether Vulkan cores (N64, PS1), GPL-2.0-or-later. From SP Kit's vkbridge.
 *
 * The emulator linked into this file has a Vulkan renderer, which needs a driver and a frontend with Vulkan. This finds the driver (ptvk_driver.c) and then, in this order:
 *   - the frontend has Vulkan and would use that same driver: the core draws on the frontend's device, no copies;
 *   - it has not: the core draws on a device of its own, and the frontend gets an ordinary XRGB8888 picture;
 *   - there is no driver: the core draws with the processor, and the player is told. It always starts.
 * With PTVK_GL the same file makes the cores for consoles without such a driver: the same emulators on OpenGL ES, in a context
 * of our own (ptvk_gl.h), else in the frontend's, else with the processor; all the rest is the same.
 * PTVK_DRIVER=file|none and PTVK_PRESENT=own|frontend decide by hand; `ptvk_probe` says what it finds. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <errno.h>
#include <signal.h>
#include <glob.h>
#include <stddef.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <linux/perf_event.h>
#include <time.h>
#include <unistd.h>
#include <libretro.h>
#define VK_NO_PROTOTYPES
#include <libretro_vulkan.h>
#include "ptvk_driver.h"
#ifdef __ANDROID__
#include <android/log.h>
#endif

#define SLOTS 4

static void (*say_too)(const char *f, va_list a);	/* ptvk_trace.h */
static void say(const char *f, ...)
{
	va_list a;
	if (say_too) {
		va_start(a, f);
		say_too(f, a);
		va_end(a);
	}
#ifdef __ANDROID__
	va_start(a, f);
	__android_log_vprint(ANDROID_LOG_INFO, "ptvk", f, a);
	va_end(a);
	return;
#endif
	va_start(a, f);
	fputs("[ptvk] ", stderr);
	vfprintf(stderr, f, a);
	fputc('\n', stderr);
	va_end(a);
}

/* ---- the real core */
#if defined(PTVK_GL)
#define PTVK_OWN_GL
#endif
#if !defined(PTVK_GL) || defined(PTVK_OWN_GL)
#define PTVK_OWN
#endif
struct kv { const char *key, *value; };
#define PTVK_VERSION "1.6.6"
#if defined(PTVK_SYS_N64)
#define WHAT "N64"
#ifdef PTVK_GL
#define SHORT "n64gl"
#define API "opengl"
#else
#define SHORT "n64"
#define API "vulkan"
#endif
#define KEY_METER "parallel-n64-pixeltether-meter"
#define KEY_PACE "parallel-n64-pixeltether-pace"
#define KEY_MODE "parallel-n64-pixeltether-mode"
#define KEY_AHEAD "parallel-n64-pixeltether-ahead"
#define KEY_FILL "parallel-n64-pixeltether-fill"
static const struct kv vulkan_set[] = { { "parallel-n64-gfxplugin", "gliden64" }, { "parallel-n64-gliden64-API", API }, { 0 } };
static const struct kv plain_set[] = { { "parallel-n64-gfxplugin", "angrylion" }, { 0 } };
#elif defined(PTVK_SYS_PSX)
#define WHAT "PS1"
#ifdef PTVK_GL
#define SHORT "psxgl"
#define API "OpenGL"
#else
#define SHORT "psx"
#define API "Vulkan"
#endif
#define KEY_METER "swanstation_PixelTether_Meter"
#define KEY_AHEAD "swanstation_PixelTether_Ahead"
static const struct kv vulkan_set[] = { { "swanstation_GPU_Renderer", API }, { 0 } };
static const struct kv plain_set[] = { { "swanstation_GPU_Renderer", "Software" }, { 0 } };
#else
#error "PTVK_SYS_N64 or PTVK_SYS_PSX"
#endif
/* Starting values where ours differ from the core's own; what the player chooses still wins. */
static const struct kv defaults[] = {
#if defined(PTVK_SYS_N64)
	{ "parallel-n64-screensize", "640x480" },
#endif
	{ 0 } };
/* Options of our own, shown before the emulator's. The link core compares and sends KEY_MODE like any other. */
static const struct own { const char *key, *desc, *info; struct retro_core_option_value v[5]; const char *def; } own_options[] = {
#if defined(PTVK_SYS_N64)
	{ KEY_MODE, "PixelTether: Picture or Speed (Restart)", "Balanced: every option below as it is chosen. Fast: 480x360 and without copies and "
	  "effects few games need, whatever is chosen below. Fastest: the same at 320x240, the N64's own size. Faithful: the slowest and closest to the "
	  "console. Linked consoles need the same one.",
	  { { "balanced", "Balanced" }, { "fast", "Fast (480x360)" }, { "fastest", "Fastest (320x240)" }, { "faithful", "Faithful" }, { 0 } }, "balanced" },
	{ KEY_PACE, "PixelTether: Keep Full Speed", "When this device falls behind, the game is told that its graphics chip takes longer: it "
	  "draws fewer pictures instead of running in slow motion. Does nothing at full speed, nor while linked.",
	  { { "enabled", "On" }, { "disabled", "Off" }, { 0 } }, "enabled" },
#endif
#ifdef PTVK_OWN
	{ KEY_AHEAD, "PixelTether: Even Out Slow Frames", "While there are frames that take too long, the game runs one to three frames ahead of the "
	  "screen, on another core of the processor: the short ones make up for the long ones. The controls answer that much later (17 to 50 ms) "
	  "for as long. Not while linked.", { { "enabled", "On" }, { "disabled", "Off" }, { 0 } }, "enabled" },
#ifdef PTVK_SYS_N64
	{ KEY_FILL, "PixelTether: Fill the Height of the Screen", "Many games, European ones above all, leave black bands at the edges, which a "
	  "television hid. They are cut off and the picture takes their place. Nothing the game draws is cut.",
	  { { "enabled", "On" }, { "disabled", "Off" }, { 0 } }, "enabled" },
#endif
#endif
	{ KEY_METER, "PixelTether: Write Speed Report", "Writes what each frame waits for (processor, GPU, copies) to PixelTether-" SHORT "-report.txt, next to "
	  "the game. Close the game and open it again to start.", { { "disabled", "Off" }, { "enabled", "On" }, { 0 } }, "disabled" },
};
#if defined(PTVK_SYS_PSX)
#include "../ptlock/pt_sha256.h"
#endif
#define N_OWN (sizeof own_options / sizeof *own_options)
#if defined(PTVK_SYS_N64)
#define G "parallel-n64-gliden64-"
/* LOD emulation stays as chosen: without it Paper Mario's kerbs and fountain get the wrong textures, and it was no faster */
static const struct kv fast_set[] = { { G "EnableCopyColorToRDRAM", "Off" }, { G "EnableCopyDepthToRDRAM", "Off" }, { G "EnableCopyAuxToRDRAM", "False" },
	{ G "EnableCopyColorFromRDRAM", "False" }, { G "EnableN64DepthCompare", "False" }, { G "EnableHWLighting", "False" },
	{ G "MultiSampling", "0" }, { G "FXAA", "0" }, { 0 } };
static const struct kv faithful_set[] = { { G "EnableCopyColorToRDRAM", "Sync" }, { G "EnableCopyDepthToRDRAM", "Software" }, { G "EnableCopyAuxToRDRAM", "True" },
	{ G "EnableN64DepthCompare", "False" }, { G "EnableLODEmulation", "True" }, { 0 } };
#undef G
/* Games whose pictures come out wrong without the copies to RDRAM (Banjo's jigsaw, Perfect Dark's blur, Conker's pause: a white
 * screen; compared here picture by picture; Tooie shares the engine): "fast" leaves them theirs. By the cartridge's code: Banjo-Kazooie, Banjo-Tooie, DK64,
 * Conker, Perfect Dark */
static const char needs_copies[][3] = { "BK", "B7", "DO", "FU", "PD" };
/* and those that get pictures into RDRAM whatever the options (Mario Kart 64's screen, Paper Mario's) */
static const char always_copies[][3] = { "KT", "MQ" };
/* Seen without them, only while not linked, so that consoles with other GPUs still can be: Bomberman 64's pictures in a frame are black, Rayman 2
 * and Donald Duck wipe from one scene to the next with a plain colour, Castlevania's menus have black boxes and Kirby 64's map of a
 * level is black. Only the copy of the colours does it, 6 to 12 % more work for the processor */
static const char looks_better[][3] = { "BM", "Y2", "DQ", "DU", "D3", "K4" };
/* How long the N64 takes to draw a list, for the game (GLideN64's PluginAPI.c), in 100000 of COUNT, 2.1 ms: meanwhile another
 * core draws it and the game goes on. Only for the games where that was measured to be worth it (4000 frames) and to change
 * nothing: as many pictures a second (5000 frames), and none that is not there without it, not even with every list read at
 * the last moment instead of the first (2400 frames). It does show elsewhere: Banjo-Kazooie and Diddy Kong Racing move
 * vertices while they are drawn. By the cartridge alone: two linked consoles have to agree. */
static const struct { char game[3]; uint8_t cycles; } list_table[] = {
	{ "8I", 4 }, { "BD", 4 }, { "BV", 4 }, { "JM", 4 }, { "O7", 4 }, { "PO", 4 }, { "SG", 4 }, { "TN", 4 }, { "YS", 4 }, { "ZS", 4 },
};
static unsigned list_cycles;
static bool copies_needed, copies_anyway, copies_wanted;
extern int pt_no_copies;
static bool cartridge_is(const uint8_t *h, const char *c)	/* byte orders: z64, v64, n64 */
{
	return h[0] == 0x80 ? h[0x3c] == c[0] && h[0x3d] == c[1] : h[0] == 0x37 ? h[0x3d] == c[0] && h[0x3c] == c[1] :
		h[0] == 0x40 && h[0x3f] == c[0] && h[0x3e] == c[1];
}
static void read_cartridge(const struct retro_game_info *g)
{
	uint8_t h[64];
	FILE *f;
	size_t i, n = 0;
	copies_needed = copies_anyway = copies_wanted = false;
	list_cycles = 0;
	if (g && g->data && g->size >= sizeof h)
		n = sizeof h, memcpy(h, g->data, n);
	else if (g && g->path && (f = fopen(g->path, "rb"))) {
		n = fread(h, 1, sizeof h, f);
		fclose(f);
	}
	if (n != sizeof h)
		return;
	for (i = 0; i < sizeof needs_copies / sizeof *needs_copies; i++)
		copies_needed |= cartridge_is(h, needs_copies[i]);
	for (i = 0; i < sizeof always_copies / sizeof *always_copies; i++)
		copies_anyway |= cartridge_is(h, always_copies[i]);
	for (i = 0; i < sizeof looks_better / sizeof *looks_better; i++)
		copies_wanted |= cartridge_is(h, looks_better[i]);
	for (i = 0; i < sizeof list_table / sizeof *list_table; i++)
		if (cartridge_is(h, list_table[i].game))
			list_cycles = list_table[i].cycles * 100000;
}
#endif
static const char *lookup(const struct kv *t, const char *key)
{
	for (; t->key; t++)
		if (!strcmp(t->key, key))
			return t->value;
	return NULL;
}
/* The emulator is in this same file: its own retro_* functions are renamed to core_retro_* when it is linked
 * (tools/build_ptvk.sh), so that ours are the ones a frontend sees. */
#define CORE_FUNCTIONS(X) X(retro_init) X(retro_deinit) X(retro_api_version) X(retro_get_system_info) \
	X(retro_get_system_av_info) X(retro_set_audio_sample) X(retro_set_audio_sample_batch) X(retro_set_input_poll) \
	X(retro_set_input_state) X(retro_set_controller_port_device) X(retro_reset) X(retro_run) X(retro_serialize_size) \
	X(retro_serialize) X(retro_unserialize) X(retro_cheat_reset) X(retro_cheat_set) X(retro_get_region) \
	X(retro_get_memory_data) X(retro_get_memory_size) X(retro_set_environment) X(retro_set_video_refresh) \
	X(retro_load_game) X(retro_load_game_special) X(retro_unload_game)
#define X(n) extern void core_##n(void);
CORE_FUNCTIONS(X)
#undef X
static void *sym(const char *n)
{
#define X(f) if (!strcmp(n, #f)) return (void *)core_##f;
	CORE_FUNCTIONS(X)
#undef X
	return NULL;
}
#define FWD(ret, name, params, args, none) \
	RETRO_API ret name params { static ret (*f) params; if (!f) f = (ret (*) params)sym(#name); if (!f) none; return f args; }
#define FWV(name, params, args) \
	RETRO_API void name params { static void (*f) params; if (!f) f = (void (*) params)sym(#name); if (f) f args; }

/* the frontend's functions; what it hands us goes through ptvk_ahead.h from here on */
static retro_input_poll_t fe_poll;
static retro_input_state_t fe_input;
#include "ptvk_ahead.h"
#define env ask_env

FWV(retro_init, (void), ())
static void trace_closed(void);
RETRO_API void retro_deinit(void)
{
	ahead_end();
	trace_closed();	/* (a game that did not load) */
	((void (*)(void))sym("retro_deinit"))();
}
FWD(unsigned, retro_api_version, (void), (), return RETRO_API_VERSION)
FWV(retro_get_system_info, (struct retro_system_info *i), (i))
FWV(retro_get_system_av_info, (struct retro_system_av_info *i), (i))
RETRO_API void retro_set_audio_sample(retro_audio_sample_t c)
{
	fe_sample = c;
	((void (*)(retro_audio_sample_t))sym("retro_set_audio_sample"))(out_sample);
}
RETRO_API void retro_set_audio_sample_batch(retro_audio_sample_batch_t c)
{
	fe_batch = c;
	((void (*)(retro_audio_sample_batch_t))sym("retro_set_audio_sample_batch"))(out_batch);
}

/* Buttons change when they are polled: once a frame is enough; some games read the controller thousands of times in one (Nightmare
 * Creatures while it waits), and each reading asks the frontend some twenty questions. Asked once, remembered until the next frame. */
static struct { unsigned at; int16_t v; } pad[4][8][3][32];	/* port, device, index, button (+16: stick clicks and the mask) */
static unsigned frame_no = 1, polled;	/* frame_no goes up at each retro_run */

static void poll_once(void)
{
	if (polled == frame_no || on_thread())
		return;
	polled = frame_no;
	if (fe_poll)
		fe_poll();
}

static int16_t input_once(unsigned port, unsigned dev, unsigned idx, unsigned id)
{
	unsigned k = id == RETRO_DEVICE_ID_JOYPAD_MASK ? 31 : id;
	if (on_thread())
		return ahead_input(port, dev, idx, k);
	if (!fe_input)
		return 0;
	if (port >= 4 || (dev != RETRO_DEVICE_JOYPAD && dev != RETRO_DEVICE_ANALOG) || idx >= 3 || k >= 32)
		return fe_input(port, dev, idx, id);
	A.want[port][dev][idx] |= 1u << k;
	if (pad[port][dev][idx][k].at != frame_no) {
		pad[port][dev][idx][k].v = fe_input(port, dev, idx, id);
		pad[port][dev][idx][k].at = frame_no;
	}
	return pad[port][dev][idx][k].v;
}

RETRO_API void retro_set_input_poll(retro_input_poll_t c)
{
	void (*f)(retro_input_poll_t) = (void (*)(retro_input_poll_t))sym("retro_set_input_poll");
	fe_poll = c;
	if (f)
		f(poll_once);
}

RETRO_API void retro_set_input_state(retro_input_state_t c)
{
	void (*f)(retro_input_state_t) = (void (*)(retro_input_state_t))sym("retro_set_input_state");
	fe_input = c;
	frame_no++;
	if (f)
		f(input_once);
}
#undef FWD
#undef FWV
/* (they may draw, or read what is drawn) */
#ifdef PTVK_OWN_GL
static void gl_enter(void);
static void gl_leave(void);
#else
#define gl_enter()
#define gl_leave()
#endif
#define FWD(ret, name, params, args, none, first) \
	RETRO_API ret name params { static ret (*f) params; ret r; first; if (!f) f = (ret (*) params)sym(#name); if (!f) none; \
		gl_enter(); r = f args; gl_leave(); return r; }
#define FWV(name, params, args, first) \
	RETRO_API void name params { static void (*f) params; first; if (!f) f = (void (*) params)sym(#name); if (f) { gl_enter(); f args; gl_leave(); } }
FWV(retro_set_controller_port_device, (unsigned p, unsigned d), (p, d), park())
FWV(retro_reset, (void), (), park_and_forget())
FWD(size_t, retro_serialize_size, (void), (), return 0, park())
FWD(bool, retro_serialize, (void *d, size_t n), (d, n), return false, park_and_stay())
FWD(bool, retro_unserialize, (const void *d, size_t n), (d, n), return false, park_and_forget())
FWV(retro_cheat_reset, (void), (), park())
FWV(retro_cheat_set, (unsigned i, bool e, const char *c), (i, e, c), park())
/* These draw nothing and are asked at any time, each frame by the link core: with a frame in the making on the other thread,
 * which has the OpenGL context then. They must neither wait for it nor want the context. */
#define FWD_ANY_TIME(ret, name, params, args, none) \
	RETRO_API ret name params { static ret (*f) params; if (!f) f = (ret (*) params)sym(#name); if (!f) return none; return f args; }
FWD_ANY_TIME(unsigned, retro_get_region, (void), (), 0)
FWD_ANY_TIME(void *, retro_get_memory_data, (unsigned i), (i), NULL)
FWD_ANY_TIME(size_t, retro_get_memory_size, (unsigned i), (i), 0)

/* ---- the speed report */
static struct {
	bool on;
	FILE *f;
	unsigned n;		/* frames in this stretch */
	unsigned pics;		/* of them, with a new picture: the game's own frames */
	unsigned w, h;		/* of the last one */
	double start, run, worst, gpu, copy, shown, sound;	/* ms */
	unsigned long total, t_pics;
	double fps;		/* full speed */
	double t_run, t_gpu, t_copy, t_shown, t_real;
} M;
static double now_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}
static void sound_waited(double ms) { if (M.on) M.sound += ms; }
#define TIMED(into, what) do { double t_ = M.on ? now_ms() : 0; what; if (M.on) (into) += now_ms() - t_; } while (0)

static PFN_vkGetInstanceProcAddr timed_gipa(PFN_vkGetInstanceProcAddr f);
static void tell(const char *t);

/* ---- Vulkan */
#define IFN(X) X(vkCreateDevice) X(vkEnumeratePhysicalDevices) X(vkGetPhysicalDeviceQueueFamilyProperties) \
	X(vkGetPhysicalDeviceMemoryProperties) X(vkGetPhysicalDeviceProperties) X(vkGetPhysicalDeviceFeatures) \
	X(vkGetDeviceProcAddr) X(vkDestroyInstance)
#define DFN(X) X(vkDestroyDevice) X(vkDeviceWaitIdle) X(vkGetDeviceQueue) X(vkQueueSubmit) X(vkCreateFence) X(vkDestroyFence) \
	X(vkWaitForFences) X(vkGetFenceStatus) X(vkResetFences) X(vkCreateCommandPool) X(vkDestroyCommandPool) X(vkAllocateCommandBuffers) \
	X(vkBeginCommandBuffer) X(vkEndCommandBuffer) X(vkCmdPipelineBarrier) X(vkCmdCopyImageToBuffer) X(vkCreateBuffer) \
	X(vkDestroyBuffer) X(vkGetBufferMemoryRequirements) X(vkAllocateMemory) X(vkFreeMemory) X(vkBindBufferMemory) \
	X(vkMapMemory) X(vkInvalidateMappedMemoryRanges)
#define DECL(n) static PFN_##n n;
IFN(DECL)
DFN(DECL)
static PFN_vkGetInstanceProcAddr gipa;

struct slot {
	VkFence fence;
	VkCommandBuffer cmd;
	VkBuffer buf;
	VkDeviceMemory mem;
	VkDeviceSize size;
	void *map;
	unsigned w, h;
	VkFormat format;
	bool busy, frame;
	double done_at;	/* tests: when a slow GPU would have it */
};
static struct {
	VkInstance instance;
	VkPhysicalDevice gpu;
	VkDevice device;
	VkQueue queue;
	uint32_t family;
	VkCommandPool pool;
	VkPhysicalDeviceMemoryProperties mp;
	struct slot s[SLOTS];
	unsigned cur;
	bool coherent, cached, ready, wanted, lost;
	bool used;	/* the emulator records with V.cur */
	double gpu_free, gpu_ms;	/* tests: a GPU that takes so long for a picture */
	const void *shown;	/* the picture the frontend had last: it may look at it again until it has another */
	struct { VkBuffer buf; VkDeviceMemory mem; } old[SLOTS];
	pthread_mutex_t lock;
} V;

static struct retro_hw_render_callback hw;
static const struct retro_hw_render_context_negotiation_interface_vulkan *neg;
static struct retro_hw_render_interface_vulkan iface;
static const struct retro_vulkan_image *image;
static const VkSemaphore *waits;
static uint32_t nwaits, ncmds, capcmds;
static VkCommandBuffer *cmds;
static VkSemaphore signal_sem;

static void set_image(void *h, const struct retro_vulkan_image *i, uint32_t n, const VkSemaphore *s, uint32_t fam)
{
	(void)h; (void)fam;
	image = i;
	nwaits = n;
	waits = s;
}
static uint32_t sync_index(void *h) { (void)h; V.used = true; return V.cur; }
static uint32_t sync_mask(void *h) { (void)h; return (1u << SLOTS) - 1; }
static void set_cmds(void *h, uint32_t n, const VkCommandBuffer *c)
{
	(void)h;
	if (n + 1 > capcmds) {
		VkCommandBuffer *p = realloc(cmds, (n + 8) * sizeof *p);
		if (!p)
			return;
		cmds = p;
		capcmds = n + 8;
	}
	memcpy(cmds, c, n * sizeof *c);
	ncmds = n;
}
static void wait_slot(struct slot *s)
{
	VkResult r = VK_SUCCESS;
	if (s->busy) {
		/* Drivers have said "timeout" long before it: the time is ours. A stopped GPU ends the picture for good, a slow one must not. */
		double from = now_ms();
		while ((r = vkWaitForFences(V.device, 1, &s->fence, VK_TRUE, 1000000000ull)) == VK_TIMEOUT && now_ms() - from < 5000)
			usleep(200);
		while (now_ms() < s->done_at)
			usleep(200);
		if (M.on)
			M.gpu += now_ms() - from;
	}
	if (r != VK_SUCCESS && !V.lost) {
		V.lost = true;
		say("the GPU did not finish a frame (%d)", (int)r);
		tell(WHAT ": the GPU stopped answering. Save if you can and start the game again");
	}
	s->busy = false;
}
static bool slot_ready(struct slot *s)
{
	return !s->busy || (vkGetFenceStatus(V.device, s->fence) != VK_NOT_READY && now_ms() >= s->done_at);
}
static void wait_sync(void *h) { (void)h; V.used = true; wait_slot(&V.s[V.cur]); }
static void lockq(void *h) { (void)h; pthread_mutex_lock(&V.lock); }
static void unlockq(void *h) { (void)h; pthread_mutex_unlock(&V.lock); }
static void set_signal(void *h, VkSemaphore s) { (void)h; signal_sem = s; }

static VkInstance make_instance(void *o, const VkInstanceCreateInfo *ci)
{
	PFN_vkCreateInstance f = (PFN_vkCreateInstance)gipa(NULL, "vkCreateInstance");
	VkInstance i = VK_NULL_HANDLE;
	VkResult r = f ? f(ci, NULL, &i) : VK_ERROR_INITIALIZATION_FAILED;
	(void)o;
	if (r != VK_SUCCESS)
		say("vkCreateInstance: %d", r);
	return r == VK_SUCCESS ? i : VK_NULL_HANDLE;
}
static VkDevice make_device(VkPhysicalDevice gpu, void *o, const VkDeviceCreateInfo *ci)
{
	VkDevice d = VK_NULL_HANDLE;
	VkResult r = vkCreateDevice(gpu, ci, NULL, &d);
	(void)o;
	if (r != VK_SUCCESS)
		say("vkCreateDevice: %d", r);
	return r == VK_SUCCESS ? d : VK_NULL_HANDLE;
}

static void vk_stop(void)
{
	unsigned i;
	if (V.device) {
		vkDeviceWaitIdle(V.device);
		if (V.ready && hw.context_destroy)
			hw.context_destroy();
		if (neg && neg->destroy_device)
			neg->destroy_device();
		vkDeviceWaitIdle(V.device);
		for (i = 0; i < SLOTS; i++) {
			struct slot *s = &V.s[i];
			if (s->fence) vkDestroyFence(V.device, s->fence, NULL);
			if (s->buf) vkDestroyBuffer(V.device, s->buf, NULL);
			if (s->mem) vkFreeMemory(V.device, s->mem, NULL);
			if (V.old[i].buf) vkDestroyBuffer(V.device, V.old[i].buf, NULL);
			if (V.old[i].mem) vkFreeMemory(V.device, V.old[i].mem, NULL);
		}
		if (V.pool) vkDestroyCommandPool(V.device, V.pool, NULL);
		vkDestroyDevice(V.device, NULL);
	}
	if (V.instance)
		vkDestroyInstance(V.instance, NULL);
	memset(&V, 0, sizeof V);
	unsetenv("PT_WINDOW_BGRA");
	image = NULL;
	nwaits = ncmds = 0;
	signal_sem = VK_NULL_HANDLE;
}

/* ---- which driver, and who draws */
static enum { UNDECIDED, OWN, FRONTEND, PLAIN } mode;	/* in the order they are tried */
static struct ptvk_driver driver;
#ifdef PTVK_GL
static bool gl_refused;	/* the frontend has no OpenGL */
#ifdef PTVK_OWN_GL
static bool gl_open(void);
static void gl_stop(void (*unload)(void));
#endif
#endif
static void say_line(const char *t) { say("%s", t); }
static void tell(const char *t)
{
	struct retro_message m = { t, 360 };
	say("%s", t);
	env(RETRO_ENVIRONMENT_SET_MESSAGE, &m);
}
static bool option_is(const char *key, const char *value)
{
	struct retro_variable v = { key, NULL };
	return env(RETRO_ENVIRONMENT_GET_VARIABLE, &v) && v.value && !strcmp(v.value, value);
}
static bool our_file(char *path, size_t n, const char *name)
{
	const char *dir = NULL;
	if (!env(RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY, &dir) || !dir || !*dir || strlen(dir) + strlen(name) + 16 > n)
		return false;
	sprintf(path, "%s/PixelTether", dir);
	if (mkdir(path, 0755) && errno != EEXIST)
		return false;
	sprintf(path, "%s/PixelTether/%s", dir, name);
	return true;
}

/* A driver may pass the probe and still fail with a whole emulator. What is about to be tried is written down first and
 * crossed out once it has drawn; two starts in a row that never got there and the next one tries the next way: our
 * own device, the frontend's where it can be used, the processor. That last one is slow, so after a few starts Vulkan gets another chance.
 * Another driver or version of this starts afresh. */
#define ENOUGH 60	/* pictures */
#ifdef PTVK_GL
#define PLAN_FILE "opengl-" SHORT ".txt"
#define API_NAME "OpenGL"
#define PLAN_VERSION PTVK_VERSION "b"	/* what 1.6.0 wrote down was its own fault: it ended in the slowest way */
#else
#define PLAN_FILE "vulkan-" SHORT ".txt"
#define API_NAME "Vulkan"
#define PLAN_VERSION PTVK_VERSION
#endif
static struct { int from, fails, plain; unsigned drawn; bool armed; } B;
/* The driver in use. SP Kit can bring a newer one under the same file name, and the failures of the old one are not the new one's */
#define MALISX2_081 0xebed737bu	/* malisx2 0.8.1, which every console had up to 1.6.3: the same key and link identity as there */
static const char *driver_key(char *key, size_t n)
{
	int k = snprintf(key, n, "%s own-first %s %s", PLAN_VERSION, driver.lib, driver.gpu);
	if (driver.build && driver.build != MALISX2_081 && k > 0 && (size_t)k < n)
		snprintf(key + k, n - k, " %08x", driver.build);
	return key;
}
static void plan_write(void)
{
	char path[1024], tmp[1032], key[1024];
	FILE *f;
	if (!our_file(path, sizeof path, PLAN_FILE))
		return;
	sprintf(tmp, "%s.new", path);
	if (!(f = fopen(tmp, "w")))
		return;
	fprintf(f, "%s\n%d %d %d\n", driver_key(key, sizeof key), B.from, B.fails, B.plain);
	fflush(f);
	fsync(fileno(f));
	if (fclose(f) || rename(tmp, path))
		unlink(tmp);
}
static void plan_read(void)
{
	char path[1024], had[1024] = "", key[1024];
	FILE *f;
	if (!our_file(path, sizeof path, PLAN_FILE) || !(f = fopen(path, "r")))
		return;
	driver_key(key, sizeof key);
	if (!fgets(had, sizeof had, f) || (had[strcspn(had, "\n")] = 0, strcmp(had, key)) || fscanf(f, "%d %d %d", &B.from, &B.fails, &B.plain) != 3)
		B.from = B.fails = B.plain = 0;
	fclose(f);
}
static bool can_share;	/* the frontend has a Vulkan device on this driver */
static void plan_begin(void)
{
#ifdef PTVK_GL
	if (mode != OWN)	/* the frontend is drawing with this very driver already */
		return;
	can_share = true;
#endif
	if (mode == PLAIN || getenv("PTVK_PRESENT"))
		return;
	plan_read();
	if (B.fails >= 2) {
		B.from = (B.from > (int)mode ? B.from : (int)mode) + 1;
		B.fails = B.plain = 0;
		say("the last starts did not draw: trying another way");
	}
	if (B.from >= PLAIN && ++B.plain > 3) {
		B.from = 0;
		B.fails = 1;
		B.plain = 0;
	}
	if (B.from > (int)mode)
		mode = B.from >= PLAIN || !can_share ? PLAIN : FRONTEND;
#ifdef PTVK_OWN_GL
	if (mode != OWN)	/* the emulator is not to end up in ours */
		gl_stop(NULL);
#endif
	say("this start: %s", mode == PLAIN ? "the processor" : mode == OWN ? "our own device" : "the frontend's device");
	if (mode == PLAIN)
		tell(WHAT ": " API_NAME " did not start here, drawing with the processor (slow). Choose the ordinary " WHAT " core");
	else {
		B.fails++;
		B.armed = true;
		B.drawn = 0;
	}
	plan_write();
}
#if defined(PTVK_SYS_N64)
static bool is_fast(void) { return option_is(KEY_MODE, "fast") || option_is(KEY_MODE, "fastest"); }
/* What the GPU draws goes back to the N64's memory through those copies, and no two kinds of GPU draw the same to the bit: two
 * linked consoles would drift apart. The link core puts this in what both must have the same: the GPU, or "any" with no copies. */
static void tell_link(void)
{
	char id[16] = "any";
	if (mode == PLAIN)
		strcpy(id, "cpu");
	else if (copies_needed || copies_anyway || !is_fast()) {
		uint32_t x = 2166136261u;
		const char *c = driver.gpu, *end = strrchr(c, ',');	/* its last part is the memory */
		for (; *c && c != end; c++)
			x = (x ^ (uint8_t)*c) * 16777619u;
		if (driver.build && driver.build != MALISX2_081)	/* another driver, or another version of it, need not draw the same */
			x = (x ^ driver.build) * 16777619u;
		snprintf(id, sizeof id, "%06x", x & 0xffffff);
#ifdef PTVK_GL
		id[0] = 'G';	/* the same GPU does not draw the same with the other driver */
#endif
	}
	setenv("PTVK_N64_GPU", id, 1);
	say("for the link, this GPU and driver are %s (driver build %08x)", id, driver.build);
}
#endif
#ifdef PTVK_GL
/* which GPU it is can be asked once there is a context */
static retro_hw_context_reset_t core_reset;
static retro_hw_get_proc_address_t gl_function;
static void context_is_there(void)
{
	const unsigned char *(*get)(unsigned) = (const unsigned char *(*)(unsigned))(gl_function ? gl_function("glGetString") : NULL);
	const unsigned char *name;
	if (!get)
		get = (const unsigned char *(*)(unsigned))dlsym(RTLD_DEFAULT, "glGetString");
	name = get ? get(0x1F01) : NULL;	/* GL_RENDERER */
	snprintf(driver.gpu, sizeof driver.gpu, "%s", name ? (const char *)name : "OpenGL");
	say("%s: %s, OpenGL", WHAT, driver.gpu);
#if defined(PTVK_SYS_N64)
	tell_link();
#endif
	if (core_reset)
		core_reset();
}
#endif
static void plan_worked(void)
{
	if (!B.armed)
		return;
	B.armed = false;
	B.fails = 0;
	plan_write();
}
static void decide(void)
{
	const char *p = getenv("PTVK_PRESENT");
	unsigned pref = RETRO_HW_CONTEXT_NONE;
	bool shares;
	if (mode != UNDECIDED)
		return;
#ifdef PTVK_OWN_GL
	if (!gl_refused && !(p && !strcmp(p, "frontend")) && !(getenv("PTVK_DRIVER") && !strcmp(getenv("PTVK_DRIVER"), "none")) && gl_open()) {
		mode = OWN;
		return;
	}
#endif
#ifdef PTVK_GL
	mode = gl_refused || (getenv("PTVK_DRIVER") && !strcmp(getenv("PTVK_DRIVER"), "none")) ? PLAIN : FRONTEND;
	snprintf(driver.gpu, sizeof driver.gpu, "OpenGL");
	return;
#endif
#ifdef __ANDROID__
	/* Android's own loader and driver, the only ones an app may open */
	snprintf(driver.lib, sizeof driver.lib, "libvulkan.so");
	mode = OWN;
	return;
#endif
	if (!ptvk_find_driver(NULL, &driver, say_line)) {
		tell(WHAT ": no Vulkan driver works here, drawing with the processor (slow)");
		mode = PLAIN;
		return;
	}
	/* Pickles on the muOS port for RK3326 shares images between Vulkan and GL where the kernel has this heap */
	{
		char comm[32] = "";
		FILE *f = fopen("/proc/self/comm", "r");
		if (f) {
			if (!fgets(comm, sizeof comm, f))
				comm[0] = 0;
			fclose(f);
		}
		shares = !strncmp(comm, "muxretro", 8) && !access("/dev/dma_heap/system-uncached", R_OK | W_OK);
	}
	if (!env(RETRO_ENVIRONMENT_GET_PREFERRED_HW_RENDER, &pref))
		pref = RETRO_HW_CONTEXT_NONE;
	/* Our own device first, even so: only there can slow frames be evened out and black bands cut off, and handing over a
	 * picture of these sizes takes 0.2 to 0.4 ms (H700). The frontend's is the second way */
	can_share = driver.system && (pref == RETRO_HW_CONTEXT_VULKAN || shares);
	mode = OWN;
	if (p && !strcmp(p, "own"))
		mode = OWN;
	if (p && !strcmp(p, "frontend"))
		mode = FRONTEND;
	say("%s: %s, drawn on %s device", WHAT, driver.gpu, mode == OWN ? "our own" : "the frontend's");
}
/* the option values that go with that */
#if defined(PTVK_SYS_PSX)
static bool is_linked(void)
{
	const char *l = getenv("PT_LINKED");
	return l && *l == '1';
}
/* The emulator says which BIOS it has, and the link core compares it */
extern void (*pt_bios_loaded)(const uint8_t *image, size_t size);
static void bios_loaded(const uint8_t *image, size_t size)
{
	pt_sha256 s;
	uint8_t d[32];
	char hex[65];
	pt_sha256_init(&s);
	pt_sha256_update(&s, image, size);
	pt_sha256_final(&s, d);
	pt_hex(d, 32, hex);
	setenv("PTVK_PSX_BIOS", hex, 1);
}
#endif
static const char *forced(const char *key)
{
#if defined(PTVK_SYS_PSX)
	/* No two kinds of GPU draw the same to the bit, and games read their pictures back: linked, the processor draws them too, and what is read is its own */
	if (!strcmp(key, "swanstation_GPU_UseSoftwareRendererForReadbacks") && is_linked())
		return "true";
#endif
	if (!lookup(vulkan_set, key)) {
#if defined(PTVK_SYS_N64)
		if (!strcmp(key, "parallel-n64-screensize") && is_fast())
			return option_is(KEY_MODE, "fastest") ? "320x240" : "480x360";
		static const char *without;
		if (!without && !(without = getenv("PTVK_TEST_WITHOUT")))
			without = "";
		if (lookup(fast_set, key) && is_fast() && !(copies_needed && strstr(key, "ToRDRAM") && !(*without && strstr(key, without)))
			&& !(copies_wanted && strstr(key, "CopyColorToRDRAM")))
			return lookup(fast_set, key);
		if (lookup(faithful_set, key) && option_is(KEY_MODE, "faithful"))
			return lookup(faithful_set, key);
#endif
		return NULL;
	}
	decide();
	return lookup(mode == PLAIN ? plain_set : vulkan_set, key);
}

static bool vk_start(void)
{
	static const VkApplicationInfo plain = { VK_STRUCTURE_TYPE_APPLICATION_INFO, NULL, "PixelTether", 0, "ptvk", 0, VK_API_VERSION_1_1 };
	const VkApplicationInfo *app = neg && neg->get_application_info ? neg->get_application_info() : NULL;
	VkInstanceCreateInfo ii = { VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO };
	struct retro_vulkan_context c;
	VkPhysicalDeviceProperties pp;
	pthread_mutexattr_t ma;
	uint32_t n = 1;
	unsigned i;
	bool ok = false;

	gipa = (PFN_vkGetInstanceProcAddr)ptvk_open_driver(&driver, say_line);
	if (!gipa)
		return false;
	pthread_mutexattr_init(&ma);
	pthread_mutexattr_settype(&ma, PTHREAD_MUTEX_RECURSIVE);
	pthread_mutex_init(&V.lock, &ma);
	if (!app)
		app = &plain;
	ii.pApplicationInfo = app;
	V.instance = neg && neg->interface_version >= 2 && neg->create_instance ?
		neg->create_instance(timed_gipa(gipa), app, make_instance, NULL) : make_instance(NULL, &ii);
	if (!V.instance)
		return false;
#define LOADI(n) if (!(n = (PFN_##n)gipa(V.instance, #n))) { say("no " #n); return false; }
	IFN(LOADI)
	if (vkEnumeratePhysicalDevices(V.instance, &n, &V.gpu) < 0 || !n) {
		say("no Vulkan GPU");
		return false;
	}
	memset(&c, 0, sizeof c);
	if (neg && neg->interface_version >= 2 && neg->create_device2)
		ok = neg->create_device2(&c, V.instance, V.gpu, VK_NULL_HANDLE, timed_gipa(gipa), make_device, NULL);
	else if (neg && neg->create_device) {
		static const VkPhysicalDeviceFeatures none;
		ok = neg->create_device(&c, V.instance, V.gpu, VK_NULL_HANDLE, timed_gipa(gipa), NULL, 0, NULL, 0, &none);
	}
	if (ok) {
		V.gpu = c.gpu;
		V.device = c.device;
		V.queue = c.queue;
		V.family = c.queue_family_index;
	} else {
		float prio = 1;
		VkQueueFamilyProperties q[16];
		VkPhysicalDeviceFeatures ft;
		VkDeviceQueueCreateInfo qi = { VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO };
		VkDeviceCreateInfo di = { VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO };
		n = 16;
		vkGetPhysicalDeviceQueueFamilyProperties(V.gpu, &n, q);
		for (i = 0; i < n && !(q[i].queueFlags & VK_QUEUE_GRAPHICS_BIT); i++) ;
		if (i == n)
			return false;
		V.family = i;
		qi.queueFamilyIndex = i;
		qi.queueCount = 1;
		qi.pQueuePriorities = &prio;
		vkGetPhysicalDeviceFeatures(V.gpu, &ft);
		di.queueCreateInfoCount = 1;
		di.pQueueCreateInfos = &qi;
		di.pEnabledFeatures = &ft;
		if (!(V.device = make_device(V.gpu, NULL, &di)))
			return false;
	}
#define LOADD(n) if (!(n = (PFN_##n)vkGetDeviceProcAddr(V.device, #n))) { say("no " #n); return false; }
	DFN(LOADD)
	if (!V.queue)
		vkGetDeviceQueue(V.device, V.family, 0, &V.queue);
	vkGetPhysicalDeviceMemoryProperties(V.gpu, &V.mp);
	vkGetPhysicalDeviceProperties(V.gpu, &pp);
	{
		VkCommandPoolCreateInfo pi = { VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, NULL, VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, V.family };
		VkCommandBufferAllocateInfo ai = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO };
		VkFenceCreateInfo fi = { VK_STRUCTURE_TYPE_FENCE_CREATE_INFO };
		if (vkCreateCommandPool(V.device, &pi, NULL, &V.pool) != VK_SUCCESS)
			return false;
		ai.commandPool = V.pool;
		ai.commandBufferCount = 1;
		for (i = 0; i < SLOTS; i++)
			if (vkAllocateCommandBuffers(V.device, &ai, &V.s[i].cmd) != VK_SUCCESS ||
			    vkCreateFence(V.device, &fi, NULL, &V.s[i].fence) != VK_SUCCESS)
				return false;
	}
	PFN_vkGetInstanceProcAddr given = timed_gipa(gipa);
	iface = (struct retro_hw_render_interface_vulkan){
		RETRO_HW_RENDER_INTERFACE_VULKAN, RETRO_HW_RENDER_INTERFACE_VULKAN_VERSION, &V,
		V.instance, V.gpu, V.device, (PFN_vkGetDeviceProcAddr)given(V.instance, "vkGetDeviceProcAddr"), given, V.queue, V.family,
		set_image, sync_index, sync_mask, set_cmds, wait_sync, lockq, unlockq, set_signal };
#ifdef __ANDROID__
	/* nobody asked before: an app has one driver, and it says itself which version it is */
	snprintf(driver.gpu, sizeof driver.gpu, "%s, Vulkan %u.%u,", pp.deviceName, VK_VERSION_MAJOR(pp.apiVersion), VK_VERSION_MINOR(pp.apiVersion));
	driver.build = pp.driverVersion;
#if defined(PTVK_SYS_N64)
	tell_link();
#endif
#endif
	say("%s, Vulkan %u.%u, device by %s", pp.deviceName, VK_VERSION_MAJOR(pp.apiVersion), VK_VERSION_MINOR(pp.apiVersion), ok ? "the core" : "ptvk");
	V.gpu_ms = getenv("PTVK_TEST_GPU") ? atof(getenv("PTVK_TEST_GPU")) : 0;
	V.ready = true;
	/* the picture in the frontend's order of colours: handed over as it is (deliver) */
	setenv("PT_WINDOW_BGRA", "1", 1);
	if (hw.context_reset)
		hw.context_reset();
	return true;
}

static bool slot_memory(struct slot *s, VkDeviceSize need)
{
	static const VkMemoryPropertyFlags want[] = {
		VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
		VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT,
		VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT };
	VkBufferCreateInfo bi = { VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO };
	VkMemoryAllocateInfo ai = { VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO };
	VkMemoryRequirements mr;
	unsigned k, t;

	if (s->size >= need)
		return true;
	for (k = 0; k < SLOTS && s->map && s->map == V.shown; k++)
		if (!V.old[k].mem) {
			V.old[k].buf = s->buf;
			V.old[k].mem = s->mem;
			s->buf = VK_NULL_HANDLE;
			s->mem = VK_NULL_HANDLE;
			break;
		}
	if (s->buf) vkDestroyBuffer(V.device, s->buf, NULL);
	if (s->mem) vkFreeMemory(V.device, s->mem, NULL);
	s->map = NULL;
	s->buf = VK_NULL_HANDLE; s->mem = VK_NULL_HANDLE; s->size = 0;
	bi.size = need;
	bi.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
	if (vkCreateBuffer(V.device, &bi, NULL, &s->buf) != VK_SUCCESS)
		return false;
	vkGetBufferMemoryRequirements(V.device, s->buf, &mr);
	for (k = 0; k < 3; k++)
		for (t = 0; t < V.mp.memoryTypeCount; t++)
			if ((mr.memoryTypeBits >> t & 1) && (V.mp.memoryTypes[t].propertyFlags & want[k]) == want[k])
				goto found;
	return false;
found:
	V.coherent = V.mp.memoryTypes[t].propertyFlags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
	V.cached = V.mp.memoryTypes[t].propertyFlags & VK_MEMORY_PROPERTY_HOST_CACHED_BIT;
	ai.allocationSize = mr.size;
	ai.memoryTypeIndex = t;
	if (vkAllocateMemory(V.device, &ai, NULL, &s->mem) != VK_SUCCESS ||
	    vkBindBufferMemory(V.device, s->buf, s->mem, 0) != VK_SUCCESS ||
	    vkMapMemory(V.device, s->mem, 0, VK_WHOLE_SIZE, 0, &s->map) != VK_SUCCESS)
		return false;
	s->size = need;
	return true;
}

static void record(struct slot *s, unsigned w, unsigned h)
{
	VkCommandBufferBeginInfo bi = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, NULL, VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT, NULL };
	VkImageMemoryBarrier b = { VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER };
	VkBufferMemoryBarrier hb = { VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER };
	const VkImageSubresourceRange *r = &image->create_info.subresourceRange;
	bool general = image->image_layout == VK_IMAGE_LAYOUT_GENERAL;
	VkImageLayout src = general ? VK_IMAGE_LAYOUT_GENERAL : VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
	VkBufferImageCopy c = { 0 };

	vkBeginCommandBuffer(s->cmd, &bi);
	b.srcAccessMask = VK_ACCESS_MEMORY_WRITE_BIT;
	b.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
	b.oldLayout = image->image_layout;
	b.newLayout = src;
	b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
	b.image = image->create_info.image;
	b.subresourceRange = *r;
	vkCmdPipelineBarrier(s->cmd, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1, &b);
	c.imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
	c.imageSubresource.mipLevel = r->baseMipLevel;
	c.imageSubresource.baseArrayLayer = r->baseArrayLayer;
	c.imageSubresource.layerCount = 1;
	c.imageExtent.width = w;
	c.imageExtent.height = h;
	c.imageExtent.depth = 1;
	vkCmdCopyImageToBuffer(s->cmd, image->create_info.image, src, s->buf, 1, &c);
	b.srcAccessMask = 0;
	b.dstAccessMask = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
	b.oldLayout = src;
	b.newLayout = image->image_layout;
	hb.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
	hb.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
	hb.srcQueueFamilyIndex = hb.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
	hb.buffer = s->buf;
	hb.size = VK_WHOLE_SIZE;
	vkCmdPipelineBarrier(s->cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT | VK_PIPELINE_STAGE_HOST_BIT,
		0, 0, NULL, 1, &hb, 1, &b);
	vkEndCommandBuffer(s->cmd);
	s->w = w;
	s->h = h;
	s->format = image->create_info.format;
}

/* ---- picture out */
static enum retro_pixel_format core_format = RETRO_PIXEL_FORMAT_0RGB1555;
static uint32_t *out;
static size_t out_size;

#if defined(PTVK_SYS_N64) && defined(PTVK_OWN)
/* The black bands at a picture's edges, in 240ths of its height and 320ths of its width: top, bottom, left, right. What a game
 * has drawn in once is never cut again, and neither is more than what games were seen to leave (48 of them), so that a film's black
 * bars stay. A picture is looked at before it is shown: nothing drawn is ever missing. The shape stays 4:3, as declared: the
 * European versions with the widest bands are the American picture squeezed into fewer lines. */
static struct { bool on; unsigned cut[4], w, h; } F;
static const unsigned most_cut[4] = { 28, 28, 20, 20 };
/* how many of @n lines from an edge on have nothing to see (one pixel is not enough); a line is a row of @len pixels, or a column, all of
 * which are counted at once, row by row as they are in memory */
#define FILL_MOST 512
static unsigned dark_rows(const char *p, ptrdiff_t step, unsigned n, unsigned len)
{
	unsigned i, x, k;
	for (i = 0; i < n; i++, p += step) {
		const uint32_t *row = (const uint32_t *)p;
		for (x = k = 0; x + 32 <= len && k <= 1; ) {
			unsigned to = x + 32, some = 0;
			for (; x < to; x++)
				some += (row[x] & 0xf0f0f0) != 0;
			k += some;
		}
		for (; x < len; x++)
			k += (row[x] & 0xf0f0f0) != 0;
		if (k > 1)
			break;
	}
	return i;
}
static void lit_columns(uint32_t *k, const char *p, size_t pitch, unsigned n, unsigned h)
{
	unsigned x;
	memset(k, 0, n * sizeof *k);
	for (; h; h--, p += pitch)
		for (x = 0; x < n; x++)
			k[x] += (((const uint32_t *)p)[x] & 0xf0f0f0) != 0;
}
static void fill_begin(void)
{
	F.on = !option_is(KEY_FILL, "disabled");
	F.w = F.h = 0;
	memcpy(F.cut, most_cut, sizeof F.cut);
}
static const void *fill(const void *data, unsigned *w, unsigned *h, size_t pitch)
{
	const char *p = data;
	unsigned e, W = *w, H = *h, c[4];
	if (W < 160 || H < 120)
		return data;
	for (e = 0; e < 4; e++) {
		unsigned size = e < 2 ? H : W, of = e < 2 ? 240 : 320, i, n = F.cut[e] * size / of;
		if (n > FILL_MOST)
			n = FILL_MOST;
		if (e < 2)
			i = dark_rows(e ? p + (H - 1) * pitch : p, e ? -(ptrdiff_t)pitch : (ptrdiff_t)pitch, n, W);
		else {
			uint32_t k[FILL_MOST];
			lit_columns(k, e == 2 ? p : p + (W - n) * 4, pitch, n, H);
			for (i = 0; i < n && k[e == 2 ? i : n - 1 - i] <= 1; i++)
				;
		}
		if (i < n)
			F.cut[e] = i * of / size;
		c[e] = F.cut[e] * size / of;
	}
	*w = W - c[2] - c[3];
	*h = H - c[0] - c[1];
	return p + c[0] * pitch + c[2] * 4;
}
#endif

static bool tracing(void);
static void trace_shown(const void *data, unsigned w, unsigned h, size_t pitch);
static void show(const void *data, unsigned w, unsigned h, size_t pitch)
{
	if (tracing())
		trace_shown(data, w, h, pitch);
#if defined(PTVK_SYS_N64) && defined(PTVK_OWN)
	if (F.on && mode != FRONTEND) {
		if (data) {
			data = fill(data, &w, &h, pitch);
			F.w = w, F.h = h;
		} else if (F.w)		/* the same picture again: its size too */
			w = F.w, h = F.h;
	}
#endif
	TIMED(M.shown, out_video(data, w, h, pitch));
}

static uint32_t *out_buffer(size_t px)
{
	if (px > out_size) {
		free(out);
		out = malloc(px * 4);
		out_size = out ? px : 0;
	}
	return out;
}

/* The pictures the bridge can read, all of 4 bytes. Any other is refused before it is copied: it would come out
 * wrong, and one of 8 bytes would not fit in the slot. */
static bool readable(VkFormat f)
{
	static VkFormat told = VK_FORMAT_UNDEFINED;
	static bool said;
	switch (f) {
	case VK_FORMAT_R8G8B8A8_UNORM:
	case VK_FORMAT_R8G8B8A8_SRGB:
	case VK_FORMAT_A8B8G8R8_UNORM_PACK32:
	case VK_FORMAT_A8B8G8R8_SRGB_PACK32:
	case VK_FORMAT_B8G8R8A8_UNORM:
	case VK_FORMAT_B8G8R8A8_SRGB:
	case VK_FORMAT_A2B10G10R10_UNORM_PACK32:
		return true;
	default:
		if (!said || told != f)
			say("picture format %d is not supported: nothing to show", f);
		said = true;
		told = f;
		return false;
	}
}

static void deliver(struct slot *s)
{
	const uint32_t *in = s->map;
	size_t n = (size_t)s->w * s->h, i;
	bool as_is = V.cached && (s->format == VK_FORMAT_B8G8R8A8_UNORM || s->format == VK_FORMAT_B8G8R8A8_SRGB);
	uint32_t *o = as_is ? NULL : out_buffer(n);
	double t;

	s->frame = false;
	wait_slot(s);
	if (!o && !as_is)
		return;
	if (!V.coherent) {
		VkMappedMemoryRange r = { VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE, NULL, s->mem, 0, VK_WHOLE_SIZE };
		vkInvalidateMappedMemoryRanges(V.device, 1, &r);
	}
	if (as_is) {	/* nothing to copy: the GPU left it as the frontend wants it */
		show(in, s->w, s->h, (size_t)s->w * 4);
		V.shown = in;
		for (i = 0; i < SLOTS; i++)
			if (V.old[i].mem) {
				vkDestroyBuffer(V.device, V.old[i].buf, NULL);
				vkFreeMemory(V.device, V.old[i].mem, NULL);
				V.old[i].buf = VK_NULL_HANDLE;
				V.old[i].mem = VK_NULL_HANDLE;
			}
		return;
	}
	t = M.on ? now_ms() : 0;
	switch (s->format) {
	case VK_FORMAT_B8G8R8A8_UNORM:
	case VK_FORMAT_B8G8R8A8_SRGB:
		memcpy(o, in, n * 4);
		break;
	case VK_FORMAT_A2B10G10R10_UNORM_PACK32:
		for (i = 0; i < n; i++)
			o[i] = (in[i] >> 2 & 0xff) << 16 | (in[i] >> 12 & 0xff) << 8 | (in[i] >> 22 & 0xff);
		break;
	default:	/* R8G8B8A8: readable() let no other through */
		for (i = 0; i < n; i++)
			o[i] = (in[i] & 0xff) << 16 | (in[i] & 0xff00) | (in[i] >> 16 & 0xff);
	}
	if (M.on)
		M.copy += now_ms() - t;
	show(o, s->w, s->h, (size_t)s->w * 4);
}

#include "ptvk_soon.h"
static bool slot_soon(struct slot *s)
{
	double from = now_ms(), until = soon_until();
	bool there;
	if (!until)
		return false;
	while (!(there = slot_ready(s)) && now_ms() < until) {	/* (drivers say "timeout" long before it) */
		double left = until - now_ms();
		if (left > 0 && vkWaitForFences(V.device, 1, &s->fence, VK_TRUE, (uint64_t)(left * 1e6)) != VK_NOT_READY)
			usleep(100);
	}
	soon_was(there, from);
	return there;
}
#ifdef PTVK_OWN_GL
#include "ptvk_gl.h"
#endif
static void refresh(const void *data, unsigned w, unsigned h, size_t pitch)
{
	struct slot *s = &V.s[V.cur], *old = NULL;
	bool frame = false;
	unsigned i;

	M.pics += data != NULL;
	if (data)
		M.w = w, M.h = h;

	if (data == RETRO_HW_FRAME_BUFFER_VALID && B.armed && !V.lost && ++B.drawn >= ENOUGH)
		plan_worked();
	if (mode == FRONTEND) {
		show(data, w, h, pitch);
		return;
	}
	if (data && data != RETRO_HW_FRAME_BUFFER_VALID) {	/* a picture the core drew without the GPU */
		uint32_t *o;
		unsigned y, x;
		if (core_format == RETRO_PIXEL_FORMAT_XRGB8888) {
			show(data, w, h, pitch);
			return;
		}
		if (!(o = out_buffer((size_t)w * h)))
			return;
		for (y = 0; y < h; y++) {
			const uint16_t *p = (const uint16_t *)((const char *)data + y * pitch);
			for (x = 0; x < w; x++) {
				uint32_t v = p[x], r, g, b;
				if (core_format == RETRO_PIXEL_FORMAT_RGB565)
					r = v >> 11, g = v >> 5 & 63, g = g << 2 | g >> 4;
				else
					r = v >> 10 & 31, g = v >> 5 & 31, g = g << 3 | g >> 2;
				b = v & 31;
				o[y * w + x] = (r << 3 | r >> 2) << 16 | g << 8 | (b << 3 | b >> 2);
			}
		}
		show(o, w, h, (size_t)w * 4);
		return;
	}
	if (!V.ready || V.lost) {
		show(NULL, w, h, 0);
		return;
	}
#ifdef PTVK_OWN_GL
	gl_refresh(data, w, h);
	return;
#endif
	for (i = 0; i < SLOTS; i++)
		if (V.s[i].frame)
			old = &V.s[i];
	if (data && image && w && h && readable(image->create_info.format)) {
		wait_slot(s);
		if (V.shown && s->map == V.shown)	/* on screen still: another slot's memory */
			for (i = 0; i < SLOTS; i++)
				if (&V.s[i] != s && !V.s[i].busy && !V.s[i].frame) {
					struct slot x = *s, *y = &V.s[i];
					s->buf = y->buf; s->mem = y->mem; s->size = y->size; s->map = y->map;
					y->buf = x.buf; y->mem = x.mem; y->size = x.size; y->map = x.map;
					break;
				}
		if (slot_memory(s, (VkDeviceSize)w * (h + 1) * 4)) {	/* (one row more: see gl_take) */
			record(s, w, h);
			frame = true;
		} else if (!V.lost) {
			V.lost = true;
			say("no memory for the picture");
		}
	}
	if (frame || ncmds || signal_sem) {
		VkPipelineStageFlags st[16];
		VkSubmitInfo si = { VK_STRUCTURE_TYPE_SUBMIT_INFO };
		VkCommandBuffer one = s->cmd;
		if (frame && ncmds)
			cmds[ncmds++] = s->cmd;
		si.pCommandBuffers = ncmds ? cmds : &one;
		si.commandBufferCount = ncmds ? ncmds : frame;
		if (data && !ncmds && nwaits && nwaits <= 16) {
			for (i = 0; i < nwaits; i++)
				st[i] = VK_PIPELINE_STAGE_ALL_COMMANDS_BIT;
			si.waitSemaphoreCount = nwaits;
			si.pWaitSemaphores = waits;
			si.pWaitDstStageMask = st;
		}
		if (signal_sem) {
			si.signalSemaphoreCount = 1;
			si.pSignalSemaphores = &signal_sem;
		}
		wait_slot(s);
		vkResetFences(V.device, 1, &s->fence);
		pthread_mutex_lock(&V.lock);
		if (vkQueueSubmit(V.queue, 1, &si, s->fence) == VK_SUCCESS)
			s->busy = V.used = true;
		else {
			frame = false;
			if (!V.lost)
				say("vkQueueSubmit failed");
			V.lost = true;
		}
		pthread_mutex_unlock(&V.lock);
	}
	ncmds = 0;
	nwaits = 0;
	signal_sem = VK_NULL_HANDLE;
	s->frame = frame;
	if (V.gpu_ms > 0 && frame) {
		double t = now_ms();
		s->done_at = V.gpu_free = (t > V.gpu_free ? t : V.gpu_free) + V.gpu_ms;
	}
	/* The CPU goes on while the GPU draws. A game draws a picture every two to six calls, and a small GPU needs about that long
	 * for one: it is shown on the first call that finds it done, and waited for only when the next one is there. So at most one
	 * picture is on its way, and the console is as fast as the slower of the two, not as both together. (With time to spare, it is
	 * shown in this very call: ptvk_soon.h.) */
	if (frame && !V.lost && slot_soon(s)) {
		if (old)	/* this one is newer */
			old->frame = false;
		deliver(s);
	} else if (old && (frame || V.lost || slot_ready(old)))
		deliver(old);
	else
		show(NULL, w, h, 0);
	/* A call that drew nothing leaves its slot to the next: only work the GPU has takes one */
	if (V.used)
		V.cur = (V.cur + 1) % SLOTS;
	V.used = false;
}

/* ---- frontend side */

/* The frontend gets the core's options with our starting values */
static const char *default_for(const char *key, const char *was)
{
	const char *v = key ? lookup(defaults, key) : NULL;
	return v ? v : was;
}
#define COPY_DEFS(name, type) \
	static type *name(const type *d, bool ours) \
	{ \
		size_t n = 0, i, k = ours ? N_OWN : 0; \
		type *c; \
		if (!d) \
			return NULL; \
		while (d[n].key) \
			n++; \
		if (!(c = calloc(k + n + 1, sizeof *c))) \
			return (type *)d; \
		for (i = 0; i < k; i++) { \
			c[i].key = own_options[i].key; \
			c[i].desc = own_options[i].desc; \
			c[i].info = own_options[i].info; \
			memcpy(c[i].values, own_options[i].v, sizeof own_options[i].v); \
			c[i].default_value = own_options[i].def; \
		} \
		memcpy(c + k, d, (n + 1) * sizeof *c); \
		for (i = k; i < k + n; i++) \
			c[i].default_value = default_for(c[i].key, c[i].default_value); \
		return c; \
	}
COPY_DEFS(defs1, struct retro_core_option_definition)
COPY_DEFS(defs2, struct retro_core_option_v2_definition)

/* The emulators also wait for the GPU by themselves. For the report only, those waits are timed as well: they get our
 * functions in place of the driver's. */
static struct {
	bool on;
	pthread_t who;		/* the thread the frontend runs us on: what others wait for costs no frame by itself */
	PFN_vkGetInstanceProcAddr gipa;
	PFN_vkGetDeviceProcAddr gdpa;
	PFN_vkWaitForFences fences;
	PFN_vkDeviceWaitIdle device;
	PFN_vkQueueWaitIdle queue;
	const struct retro_hw_render_interface_vulkan *real;
	const struct retro_hw_render_context_negotiation_interface_vulkan *neg;
} W;
#define WAITING(what) do { if (pthread_equal(W.who, pthread_self())) TIMED(M.gpu, r = what); else r = what; } while (0)
static VKAPI_ATTR VkResult VKAPI_CALL w_fences(VkDevice d, uint32_t n, const VkFence *f, VkBool32 all, uint64_t t)
{
	VkResult r;
	WAITING(W.fences(d, n, f, all, t));
	return r;
}
static VKAPI_ATTR VkResult VKAPI_CALL w_device(VkDevice d) { VkResult r; WAITING(W.device(d)); return r; }
static VKAPI_ATTR VkResult VKAPI_CALL w_queue(VkQueue q) { VkResult r; WAITING(W.queue(q)); return r; }
static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL w_gdpa(VkDevice d, const char *n);
static PFN_vkVoidFunction timed_one(const char *n, PFN_vkVoidFunction f)
{
#define SWAP(name, at, ours) if (f && !strcmp(n, name)) { W.at = (void *)f; return (PFN_vkVoidFunction)ours; }
	SWAP("vkWaitForFences", fences, w_fences)
	SWAP("vkDeviceWaitIdle", device, w_device)
	SWAP("vkQueueWaitIdle", queue, w_queue)
	SWAP("vkGetDeviceProcAddr", gdpa, w_gdpa)
#undef SWAP
	return f;
}
static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL w_gdpa(VkDevice d, const char *n) { return timed_one(n, W.gdpa(d, n)); }
static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL w_gipa(VkInstance i, const char *n) { return timed_one(n, W.gipa(i, n)); }
static PFN_vkGetInstanceProcAddr timed_gipa(PFN_vkGetInstanceProcAddr f)
{
	if (!W.on)
		return f;
	W.gipa = f;
	return w_gipa;
}
static void w_sync(void *h) { TIMED(M.gpu, W.real->wait_sync_index(h)); }
/* the frontend's own device: what it hands the emulator goes through here */
static const struct retro_hw_render_interface_vulkan *timed_interface(const struct retro_hw_render_interface_vulkan *i)
{
	static struct retro_hw_render_interface_vulkan mine;
	if (!W.on || !i || i->interface_version != RETRO_HW_RENDER_INTERFACE_VULKAN_VERSION)
		return i;
	W.real = i;
	W.gdpa = i->get_device_proc_addr;
	mine = *i;
	mine.get_device_proc_addr = w_gdpa;
	mine.get_instance_proc_addr = timed_gipa(i->get_instance_proc_addr);
	mine.wait_sync_index = w_sync;
	return &mine;
}
static bool w_create(struct retro_vulkan_context *c, VkInstance i, VkPhysicalDevice g, VkSurfaceKHR s, PFN_vkGetInstanceProcAddr p,
	const char **e, unsigned ne, const char **l, unsigned nl, const VkPhysicalDeviceFeatures *f)
{
	return W.neg->create_device(c, i, g, s, timed_gipa(p), e, ne, l, nl, f);
}
static bool w_create2(struct retro_vulkan_context *c, VkInstance i, VkPhysicalDevice g, VkSurfaceKHR s, PFN_vkGetInstanceProcAddr p,
	retro_vulkan_create_device_wrapper_t w, void *o)
{
	return W.neg->create_device2(c, i, g, s, timed_gipa(p), w, o);
}
static const void *timed_negotiation(const struct retro_hw_render_context_negotiation_interface_vulkan *n)
{
	static struct retro_hw_render_context_negotiation_interface_vulkan mine;
	if (!W.on || !n)
		return n;
	W.neg = n;
	memset(&mine, 0, sizeof mine);
	memcpy(&mine, n, n->interface_version >= 2 ? sizeof mine : offsetof(struct retro_hw_render_context_negotiation_interface_vulkan, create_instance));
	if (mine.create_device)
		mine.create_device = w_create;
	if (n->interface_version >= 2 && mine.create_device2)
		mine.create_device2 = w_create2;
	return &mine;
}

/* pictures of our own are XRGB8888. Said for each game: this library may stay loaded (the phone app), and the frontend forgets */
static void tell_format(void)
{
	enum retro_pixel_format x = RETRO_PIXEL_FORMAT_XRGB8888;
	env(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &x);
}

static bool environment(unsigned cmd, void *data)
{
	switch (cmd) {
	case RETRO_ENVIRONMENT_GET_VARIABLE: {
		struct retro_variable *v = data;
		const char *f = v && v->key ? forced(v->key) : NULL;
		if (!f)
			break;
		v->value = f;
		return true;
	}
	case RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
		return env(cmd, defs1(data, true));
	case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL: {
		struct retro_core_options_intl o;
		if (!data)
			break;
		o = *(struct retro_core_options_intl *)data;
		o.us = defs1(o.us, true);
		o.local = defs1(o.local, false);
		return env(cmd, &o);
	}
	case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2: {
		struct retro_core_options_v2 o;
		if (!data)
			break;
		o = *(struct retro_core_options_v2 *)data;
		o.definitions = defs2(o.definitions, true);
		return env(cmd, &o);
	}
	case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL: {
		struct retro_core_options_v2_intl o;
		struct retro_core_options_v2 us, local;
		if (!data)
			break;
		o = *(struct retro_core_options_v2_intl *)data;
		if (o.us) {
			us = *o.us;
			us.definitions = defs2(us.definitions, true);
			o.us = &us;
		}
		if (o.local) {
			local = *o.local;
			local.definitions = defs2(local.definitions, false);
			o.local = &local;
		}
		return env(cmd, &o);
	}
#if defined(PTVK_SYS_PSX)
	case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE: {	/* forced() says something else from now on */
		static bool was;
		bool is = is_linked(), ok = env(cmd, data);
		if (is != was) {
			was = is;
			*(bool *)data = true;
			return true;
		}
		return ok;
	}
#endif
	case RETRO_ENVIRONMENT_GET_PREFERRED_HW_RENDER:
		decide();
#ifdef PTVK_GL
		if (mode != OWN)
			break;
		*(unsigned *)data = RETRO_HW_CONTEXT_OPENGLES_VERSION;
		return true;
#endif
		if (mode == PLAIN)
			break;
		*(unsigned *)data = RETRO_HW_CONTEXT_VULKAN;
		return true;
	case RETRO_ENVIRONMENT_SET_HW_RENDER: {
		struct retro_hw_render_callback *c = data;
#ifdef PTVK_GL
		decide();
		if (mode == PLAIN || c->context_type == RETRO_HW_CONTEXT_VULKAN)
			return false;
#ifdef PTVK_OWN_GL
		if (mode == OWN) {
			unsigned want = c->context_type == RETRO_HW_CONTEXT_OPENGLES_VERSION ? c->version_major * 10 + c->version_minor :
				c->context_type == RETRO_HW_CONTEXT_OPENGLES3 ? 30 : c->context_type == RETRO_HW_CONTEXT_OPENGLES2 ? 20 : 99;
			if (want > GX.version)
				return false;
			c->get_current_framebuffer = gl_framebuffer;
			c->get_proc_address = (retro_hw_get_proc_address_t)gl_proc;
			hw = *c;
			V.wanted = true;
			return true;
		}
#endif
		core_reset = c->context_reset;
		c->context_reset = context_is_there;
		if (env(cmd, data)) {
			gl_function = c->get_proc_address;
			return true;
		}
		c->context_reset = core_reset;
		gl_refused = true;
		return false;
#endif
		if (c->context_type != RETRO_HW_CONTEXT_VULKAN)
			return false;
		decide();
		if (mode == FRONTEND) {
			if (env(cmd, data))
				return true;
			say("the frontend refused Vulkan: drawing on our own device");
			mode = OWN;
			tell_format();
		}
		if (mode != OWN)
			return false;
		hw = *c;
		V.wanted = true;
		return true;
	}
	case RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE:
		if (((const struct retro_hw_render_context_negotiation_interface *)data)->interface_type != RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN)
			return false;
		if (mode == FRONTEND)
			return env(cmd, (void *)timed_negotiation(data));
		neg = data;
		return true;
	case RETRO_ENVIRONMENT_GET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_SUPPORT: {
		struct retro_hw_render_context_negotiation_interface *i = data;
		if (mode == FRONTEND)
			break;
		i->interface_version = i->interface_type == RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN ? 2 : 0;
		return true;
	}
	case RETRO_ENVIRONMENT_GET_HW_RENDER_INTERFACE:
		if (mode == FRONTEND) {
			if (!env(cmd, data))
				return false;
			*(const struct retro_hw_render_interface_vulkan **)data = timed_interface(*(const struct retro_hw_render_interface_vulkan **)data);
			return true;
		}
		if (!V.ready)
			return false;
		*(const struct retro_hw_render_interface_vulkan **)data = &iface;
		return true;
#ifdef PTVK_OWN_GL
	case RETRO_ENVIRONMENT_SET_GEOMETRY:
		gl_sizes(data);
		break;
	case RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO:
		gl_sizes(&((const struct retro_system_av_info *)data)->geometry);
		break;
#endif
	case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
		if (mode == FRONTEND)
			break;
		core_format = *(const enum retro_pixel_format *)data;
		return core_format <= RETRO_PIXEL_FORMAT_RGB565;
	}
	return env(cmd, data);
}

RETRO_API void retro_set_environment(retro_environment_t e)
{
	void (*f)(retro_environment_t) = (void (*)(retro_environment_t))sym("retro_set_environment");
	set_env(e);
	if (f)
		f(environment);
}
RETRO_API void retro_set_video_refresh(retro_video_refresh_t v)
{
	void (*f)(retro_video_refresh_t) = (void (*)(retro_video_refresh_t))sym("retro_set_video_refresh");
	video = v;
	if (f)
		f(refresh);
}

static long number_in(const char *path)
{
	long v = 0;
	FILE *f = fopen(path, "r");
	if (f) {
		if (fscanf(f, "%ld", &v) != 1)
			v = 0;
		fclose(f);
	}
	return v;
}
static long gpu_mhz(const char *what)
{
	char pat[96];
	glob_t g;
	long v = 0;
	snprintf(pat, sizeof pat, "/sys/class/devfreq/*gpu*/%s", what);
	if (!glob(pat, 0, NULL, &g) && g.gl_pathc)
		v = number_in(g.gl_pathv[0]);
	globfree(&g);
	return v / 1000000;
}
static long ram_mhz(void)
{
	return number_in("/sys/class/devfreq/dmc/cur_freq") / 1000000;
}
/* What the processor itself counts of the emulator's thread: whether it is short of work done or waits for memory. Reading them
 * needs nothing but a kernel that has them; without it the report says so and goes on. */
#define COUNTERS 5
static struct {
	int fd[COUNTERS], why;
	bool tried;
	pthread_t who;
	unsigned long long last[COUNTERS];
	double sum[COUNTERS];	/* this stretch */
} C = { .fd = { -1, -1, -1, -1, -1 } };
static void counters_close(void)
{
	int i;
	for (i = 0; i < COUNTERS; i++) {
		if (C.fd[i] >= 0)
			close(C.fd[i]);
		C.fd[i] = -1;
	}
	C.tried = false;
}
/* of the calling thread */
static void counters_open(void)
{
#if defined(__aarch64__)	/* of every ARMv8 processor: cycles, instructions, lines the code and the second cache had to fetch, pages looked up */
	static const struct { unsigned type, config; } what[COUNTERS] = { { PERF_TYPE_RAW, 0x11 }, { PERF_TYPE_RAW, 0x08 }, { PERF_TYPE_RAW, 0x01 },
		{ PERF_TYPE_RAW, 0x17 }, { PERF_TYPE_RAW, 0x05 } };
#else
	static const struct { unsigned type, config; } what[COUNTERS] = { { PERF_TYPE_HARDWARE, PERF_COUNT_HW_CPU_CYCLES },
		{ PERF_TYPE_HARDWARE, PERF_COUNT_HW_INSTRUCTIONS }, { PERF_TYPE_HW_CACHE, PERF_COUNT_HW_CACHE_L1I | PERF_COUNT_HW_CACHE_RESULT_MISS << 16 },
		{ PERF_TYPE_HARDWARE, PERF_COUNT_HW_CACHE_MISSES }, { PERF_TYPE_HW_CACHE, PERF_COUNT_HW_CACHE_DTLB | PERF_COUNT_HW_CACHE_RESULT_MISS << 16 } };
#endif
	int i;
	counters_close();
	C.tried = true;
	C.who = pthread_self();
	C.why = 0;
	for (i = 0; i < COUNTERS; i++) {
		struct perf_event_attr a;
		memset(&a, 0, sizeof a);
		a.size = sizeof a;
		a.type = what[i].type;
		a.config = what[i].config;
		a.exclude_kernel = a.exclude_hv = 1;
#ifdef __ANDROID__	/* an app that calls it may be ended by the system */
		C.fd[i] = -1;
		errno = EPERM;
#else
		C.fd[i] = (int)syscall(SYS_perf_event_open, &a, 0, -1, -1, 0);
#endif
		if (C.fd[i] < 0 && !C.why)
			C.why = errno;
		if (C.fd[i] < 0 || read(C.fd[i], &C.last[i], sizeof C.last[i]) != sizeof C.last[i])
			C.last[i] = 0;
	}
	if (C.why && M.f)
		fprintf(M.f, "processor counters: %s\n", C.fd[0] < 0 && C.fd[1] < 0 ? strerror(C.why) : "some are missing");
}
static void counters_read(void)
{
	unsigned long long v;
	int i;
	if (!C.tried || !pthread_equal(C.who, pthread_self()))
		return;
	for (i = 0; i < COUNTERS; i++)
		if (C.fd[i] >= 0 && read(C.fd[i], &v, sizeof v) == sizeof v) {
			C.sum[i] += (double)(v - C.last[i]);
			C.last[i] = v;
		}
}
static void counters_line(double frames)
{
	if (C.sum[0] > 0)
		fprintf(M.f, " | per frame: %.2f M cycles, %.2f M instructions; fetched: code %.1f K, from RAM %.1f K, pages %.1f K", C.sum[0] / frames / 1e6,
			C.sum[1] / frames / 1e6, C.sum[2] / frames / 1e3, C.sum[3] / frames / 1e3, C.sum[4] / frames / 1e3);
	memset(C.sum, 0, sizeof C.sum);
}
static void meter_line(const char *what, double frames, double pics, double real, double run, double gpu, double copy, double shown)
{
	fprintf(M.f, "%-8s %6.0f frames  %5.1f fps, %3.0f%% speed, %4.1f new pictures a second | per frame: %6.2f ms = processor %6.2f + waits for the GPU %6.2f + copies %5.2f + frontend %5.2f",
		what, frames, frames * 1e3 / real, M.fps > 0 ? frames * 1e5 / real / M.fps : 0, pics * 1e3 / real, run / frames, (run - gpu - copy - shown) / frames, gpu / frames, copy / frames, shown / frames);
}
static void meter_stretch(void)
{
	double real = now_ms() - M.start;
	if (M.n && M.f) {
		meter_line("", M.n, M.pics, real, M.run, M.gpu, M.copy, M.shown);
		fprintf(M.f, " | of it waiting for the sound %.2f", M.sound / M.n);
		fprintf(M.f, " | slowest %.1f ms | %u ahead | %lu of %lu pictures at once | %ux%u | %ld MHz, GPU %ld of %ld MHz, RAM %ld MHz, %ld C", M.worst, A.most, N.shown, N.shown + N.late, M.w, M.h,
			number_in("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq") / 1000, gpu_mhz("cur_freq"), gpu_mhz("max_freq"), ram_mhz(),
			number_in("/sys/class/thermal/thermal_zone0/temp") / 1000);
		counters_line(M.n);
		fputc('\n', M.f);
		fflush(M.f);
		M.total += M.n;
		M.t_pics += M.pics;
		M.t_run += M.run; M.t_gpu += M.gpu; M.t_copy += M.copy; M.t_shown += M.shown; M.t_real += real;
	}
	N.shown = N.late = 0;
	M.n = M.pics = 0;
	M.run = M.worst = M.gpu = M.copy = M.shown = M.sound = 0;
	M.start = now_ms();
}
/* Next to the game, where it is easy to find; in the system folder when the game is not a file of its own there (unpacked by the
 * frontend to a place that is emptied, or no path at all) or that place cannot be written to. */
static FILE *meter_open(const struct retro_game_info *g)
{
	const char *p = g ? g->path : NULL, *end = p && *p == '/' ? strrchr(p, '/') : NULL;
	char path[1024];
	struct stat st;
	FILE *f;
	if (end && !strstr(p, "/tmp/") && !strstr(p, "/cache/") && !strstr(p, "/pickles/") &&
	    snprintf(path, sizeof path, "%.*s/PixelTether-" SHORT "-report.txt", (int)(end - p), p) < (int)sizeof path &&
	    (f = fopen(path, !stat(path, &st) && st.st_size > 256 << 10 ? "w" : "a")))
		return f;
	return our_file(path, sizeof path, "meter-" SHORT ".txt") ? fopen(path, !stat(path, &st) && st.st_size > 256 << 10 ? "w" : "a") : NULL;
}
static void word_in(const char *path, char *w, size_t n)
{
	FILE *f = fopen(path, "r");
	if (!f || !fgets(w, (int)n, f))
		snprintf(w, n, "?");
	w[strcspn(w, "\n")] = 0;
	if (f)
		fclose(f);
}
#include "ptvk_trace.h"
static bool tracing(void) { return T.on; }
static void trace_shown(const void *data, unsigned w, unsigned h, size_t pitch) { trace_picture(data, w, h, pitch); }
#ifdef PTVK_OWN_GL
static void KHRONOS_APIENTRY trace_gl_says(GLenum from, GLenum type, GLuint id, GLenum how, GLsizei n, const GLchar *t, const void *x)
{
	(void)x; (void)n;
	if (how != 0x826B /* GL_DEBUG_SEVERITY_NOTIFICATION_KHR */ && T.errors++ < 60)
		trace("GPU driver: %s (%x %x %u)", t, from, type, id);
}
static void trace_gl(void)	/* with the context current */
{
	static const GLenum names[] = { GL_VENDOR, GL_RENDERER, GL_VERSION, GL_SHADING_LANGUAGE_VERSION, GL_EXTENSIONS };
	void (KHRONOS_APIENTRY *call)(void (KHRONOS_APIENTRY *)(GLenum, GLenum, GLuint, GLenum, GLsizei, const GLchar *, const void *), const void *);
	unsigned i;
	for (i = 0; i < sizeof names / sizeof *names; i++) {
		const char *t = (const char *)gl.glGetString(names[i]);
		size_t n = t ? strlen(t) : 0, at;
		for (at = 0; at < n; at += 800)
			trace("GL %.800s", t + at);
	}
	trace("EGL %s", gl.eglQueryString(GX.dpy, EGL_VERSION));
	if (has_word((const char *)gl.glGetString(GL_EXTENSIONS), "GL_KHR_debug") && (call = (__typeof__(call))gl_proc("glDebugMessageCallbackKHR")))
		call(trace_gl_says, NULL);
}
static void trace_gl_error(void)
{
	GLenum e;
	static GLenum (KHRONOS_APIENTRY *reset)(void);
	if (GX.ctx == EGL_NO_CONTEXT || V.lost || T.errors > 60)
		return;
	while ((e = gl.glGetError()) != GL_NO_ERROR && T.errors++ < 60)
		trace("GL error %#x after frame %u", e, T.frames);
	if (!reset)
		reset = (__typeof__(reset))gl_proc("glGetGraphicsResetStatusEXT");
	if (reset && (e = reset())) {
		T.errors++;
		trace("the GPU was reset (%#x) at frame %u", e, T.frames);
	}
}
#endif
static void meter_begin(const struct retro_game_info *g)
{
	static const char *const how[] = { "?", "our own device", "the frontend's device, no copies", "the processor" };
	const char *name = g && g->path ? strrchr(g->path, '/') : NULL;
	char gov[32], cpus[32];
	memset(&M, 0, sizeof M);
	if (!W.on || !(M.f = meter_open(g)))
		return;
	fprintf(M.f, "\n== %s | %s | %s, drawn on %s\n", name ? name + 1 : g && g->path ? g->path : "?", WHAT " " PTVK_VERSION, driver.gpu, how[mode]);
	word_in("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor", gov, sizeof gov);
	word_in("/sys/devices/system/cpu/online", cpus, sizeof cpus);
	fprintf(M.f, "driver: %s | processors %s, up to %ld MHz, governor %s\n", driver.lib, cpus,
		number_in("/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq") / 1000, gov);
#if defined(PTVK_SYS_N64)
	fprintf(M.f, "mode: %s, step: %s\n", option_is(KEY_MODE, "fastest") ? "fastest" : is_fast() ? "fast" : option_is(KEY_MODE, "faithful") ? "faithful" : "balanced",
		getenv("PTVK_N64_STEP") ? getenv("PTVK_N64_STEP") : "?");
#endif
	{
		struct retro_system_av_info av;
		memset(&av, 0, sizeof av);
		retro_get_system_av_info(&av);
		M.fps = av.timing.fps;
	}
	counters_close();
	memset(C.sum, 0, sizeof C.sum);
	M.on = true;
	M.start = now_ms();
}
#if defined(PTVK_SYS_N64)
/* Keeps up on a device that is too slow for the game: see pt_rdp_interval in the emulator. Every half second, by the time that
 * went by against the time that was played: late, the interval grows, the more the later; on time for a while, it shrinks a
 * step, and if that was one too many, the next try waits longer. Where fewer pictures do not make up for it (the game works as
 * much without them, or does not wait for the chip), it is taken away and tried again much later: that is seen by leaving it
 * out for a second and a half, there and then, as no two scenes cost the same. */
extern unsigned pt_rdp_interval;
extern unsigned pt_list_cycles;	/* how long the N64 takes to draw a list, for the game: see GLideN64's PluginAPI.c */
static struct {
	double field, start, test_slow, test_time;	/* ms */
	double fixed, fields, sum;				/* the interval, in fields; what it was, for the report */
	double without, with;				/* how late it is without, and with as long an interval as there is */
	unsigned n, windows, calm, wait, full, rest, look, sure;
	bool on, tried;
} P;
enum { PACE_WINDOW = 30, PACE_WAIT = 4, PACE_WAIT_MOST = 40, PACE_JUDGE = 4, PACE_LOOK = 3, PACE_REST = 60 };
#define PACE_MOST 3.25	/* fields: 20 pictures a second at 60 Hz, or a little less */
#define PACE_WORTH .88	/* what is left of the lateness has to be under this part */
static double pace_now(void)
{
	return P.test_slow > 0 ? P.test_time : now_ms();
}
static void pace_begin(void)
{
	struct retro_system_av_info av;
	const char *slow = getenv("PTVK_TEST_SLOW");	/* tests: a device so many times slower, by a clock of its own */
	memset(&P, 0, sizeof P);
	memset(&av, 0, sizeof av);
	retro_get_system_av_info(&av);
	P.on = option_is(KEY_PACE, "enabled") && av.timing.fps > 1;
	P.field = av.timing.fps > 1 ? 1e3 / av.timing.fps : 1e3 / 60;
	P.test_slow = slow ? atof(slow) : 0;
	P.wait = PACE_WAIT;
	P.start = pace_now();
	pt_rdp_interval = 0;
	pt_list_cycles = getenv("PTVK_TEST_LIST") ? (unsigned)atoi(getenv("PTVK_TEST_LIST")) : list_cycles;
	if (getenv("PTVK_TEST_FIELDS")) {
		P.on = false;
		P.fixed = atof(getenv("PTVK_TEST_FIELDS"));
	}
}
static void pace(void)
{
	const char *linked = getenv("PT_LINKED");
	const double COUNT = 46875.0;	/* a millisecond of the console's */
	double late;
	if (!P.on || (linked && *linked == '1')) {
		pt_rdp_interval = (unsigned)(P.fixed * P.field * COUNT);
		P.fields = 0;
		P.n = 0;
		P.start = pace_now();
		return;
	}
	if (++P.n < PACE_WINDOW)
		return;
	late = (pace_now() - P.start) / (P.n * P.field);
	P.start = pace_now();
	P.n = 0;
	P.windows++;
	if (late > 3)	/* a menu, a pause, a state: not the game */
		return;
	if (P.sure)
		P.sure--;
	if (P.rest) {
		P.rest--;
	} else if (P.look) {
		if (--P.look < PACE_LOOK - 1)	/* the first is of both */
			P.without += late / (PACE_LOOK - 1);
		if (!P.look) {
			if (P.with > P.without * PACE_WORTH)
				P.rest = PACE_REST;
			else {
				P.fields = PACE_MOST;
				P.sure = PACE_REST;
			}
		}
	} else if (late > 1.04) {
		double step = (late - 1) * 2;
		if (P.tried && P.calm < PACE_WAIT && (P.wait *= 2) > PACE_WAIT_MOST)
			P.wait = PACE_WAIT_MOST;
		P.tried = false;
		P.calm = 0;
		if (P.fields < PACE_MOST) {
			P.fields = (P.fields < 1 ? 1 : P.fields) + (step < .25 ? .25 : step > 1 ? 1 : step);
			if (P.fields > PACE_MOST)
				P.fields = PACE_MOST;
			P.full = 0;
			P.with = 0;
		} else if (!P.sure) {
			if (++P.full > 1)	/* the first is of before, too */
				P.with += late / (PACE_JUDGE - 1);
			if (P.full == PACE_JUDGE) {
				P.full = 0;
				P.fields = 0;
				P.without = 0;
				P.look = PACE_LOOK;
			}
		}
	} else if (++P.calm >= P.wait && P.fields > 0) {
		if (P.tried && P.wait > PACE_WAIT)
			P.wait /= 2;
		P.fields -= .25;
		if (P.fields < 1)
			P.fields = 0;
		P.tried = true;
		P.calm = 0;
	}
	if (P.fields < PACE_MOST && !P.look)
		P.full = 0, P.with = 0;
	P.sum += P.fields;
	pt_rdp_interval = (unsigned)(P.fields * P.field * COUNT);
}
#endif
static void meter_end(void)
{
#if defined(PTVK_SYS_N64)
	if (P.test_slow > 0 && M.n)
		say("test: %.1f times slower: %.1f%% speed, %.1f new pictures a second, interval %.2f fields", P.test_slow,
			M.n * P.field * 100 / P.test_time, M.pics * 1e3 / P.test_time, P.windows ? P.sum / P.windows : 0);
#endif
	if (!M.f)
		return;
	meter_stretch();
	if (M.total) {
		meter_line("ALL", M.total, M.t_pics, M.t_real, M.t_run, M.t_gpu, M.t_copy, M.t_shown);
		fputc('\n', M.f);
	}
	counters_close();
	fclose(M.f);
	memset(&M, 0, sizeof M);
}
/* The emulators catch faults on purpose (an N64 register, code that was written over). A frontend's SDL may put its own handler over
 * theirs after the game is loaded, and that one ends the program: RetroArch with an N64 game. Ours goes back before each frame. */
static struct sigaction fault_ours[2];
static bool fault_have[2];
static const int fault_sig[2] = { SIGSEGV, SIGBUS };
static bool same_handler(const struct sigaction *a, const struct sigaction *b) { return a->sa_sigaction == b->sa_sigaction; }
static void faults_note(void)	/* after the emulator ran */
{
	struct sigaction a;
	Dl_info i, me;
	int k;
	for (k = 0; k < 2; k++)
		if (!sigaction(fault_sig[k], NULL, &a) && a.sa_flags & SA_SIGINFO && a.sa_sigaction && !(fault_have[k] && same_handler(&a, &fault_ours[k])) &&
		    dladdr((void *)a.sa_sigaction, &i) && dladdr((void *)faults_note, &me) && i.dli_fbase == me.dli_fbase) {
			fault_ours[k] = a;
			fault_have[k] = true;
		}
}
static void faults_back(void)	/* before it runs */
{
	static bool told;
	struct sigaction a;
	int k;
	for (k = 0; k < 2; k++)
		if (fault_have[k] && !sigaction(fault_sig[k], NULL, &a) && !same_handler(&a, &fault_ours[k])) {
			sigaction(fault_sig[k], &fault_ours[k], NULL);
			if (!told)
				say("the frontend had taken signal %d: taken back", fault_sig[k]);
			told = true;
		}
}
static double test_heavy;	/* tests: as on a device so many times slower, in real time */
static void core_run(void)
{
	static void (*f)(void);
	struct timespec a, b;
	if (!f && !(f = (void (*)(void))sym("retro_run")))
		return;
	faults_back();
	if (!(test_heavy > 0)) {
		f();
		faults_note();
		return;
	}
	clock_gettime(CLOCK_THREAD_CPUTIME_ID, &a);
	f();
	clock_gettime(CLOCK_THREAD_CPUTIME_ID, &b);
	usleep((useconds_t)(((b.tv_sec - a.tv_sec) * 1e6 + (b.tv_nsec - a.tv_nsec) / 1e3) * (test_heavy - 1)));
}
/* One frame of the emulator, on whatever thread it is (ptvk_ahead.h) */
static void one_frame_in(void)
{
	double t;
#if defined(PTVK_SYS_N64)
	const char *linked = getenv("PT_LINKED");
	if (linked && *linked == '1' && copies_wanted && is_fast())
		pt_no_copies = 1;
#endif
	frame_no++;
#if defined(PTVK_SYS_N64)
	if (P.test_slow > 0) {
		struct timespec a, b;	/* this thread's work alone: a test machine has no GPU */
		clock_gettime(CLOCK_THREAD_CPUTIME_ID, &a);
		core_run();
		clock_gettime(CLOCK_THREAD_CPUTIME_ID, &b);
		t = ((b.tv_sec - a.tv_sec) * 1e3 + (b.tv_nsec - a.tv_nsec) / 1e6) * P.test_slow;
		P.test_time += t > P.field ? t : P.field;
		M.n++;
		pace();
		return;
	}
	pace();
#endif
	if (!M.on) {
		core_run();
		return;
	}
	W.who = pthread_self();
	if (!C.tried || !pthread_equal(C.who, W.who))
		counters_open();
	t = now_ms();
	core_run();
	t = now_ms() - t;
	M.run += t;
	if (t > M.worst)
		M.worst = t;
	if (++M.n >= 300) {
		counters_read();
		meter_stretch();
	}
}

static void one_frame(void)
{
	double t = T.on ? now_ms() : 0;
	if (T.on)
		T.step = "entering the GPU's context";
	gl_enter();
	if (T.on)
		T.step = "a frame of the game";
	one_frame_in();
	if (T.on) {
#ifdef PTVK_OWN_GL
		trace_gl_error();
#endif
		trace_frame(now_ms() - t);
		T.step = "between frames (the frontend)";
	}
	gl_leave();
}

RETRO_API void retro_run(void)
{
	ahead_run(M_field);
}
static void smooth_begin(void)
{
	struct retro_system_av_info av;
	memset(&av, 0, sizeof av);
	retro_get_system_av_info(&av);
	M_field = av.timing.fps > 1 ? 1e3 / av.timing.fps : 1e3 / 60;
	test_heavy = getenv("PTVK_TEST_HEAVY") ? atof(getenv("PTVK_TEST_HEAVY")) : 0;
#if defined(PTVK_SYS_N64) && defined(PTVK_OWN)
	fill_begin();
#endif
	soon_begin();
	ahead_begin(mode == OWN && V.ready && !option_is(KEY_AHEAD, "disabled"));
}

static bool begin(bool loaded)
{
	void (*stop)(void) = (void (*)(void))sym("retro_unload_game");
	if (!loaded && B.armed) {	/* the emulator refused the game: no fault of the driver */
		B.armed = false;
		B.fails--;
		plan_write();
	}
	if (!loaded || !V.wanted || V.ready)
		return loaded;
#ifdef PTVK_OWN_GL
	if (gl_start())
		return true;
	gl_stop(stop);
	return false;
#endif
	if (vk_start())
		return true;
	vk_stop();
	if (stop)
		stop();
	return false;
}
static void prepare(void)
{
	decide();
#if defined(PTVK_SYS_PSX)
	pt_bios_loaded = bios_loaded;
#endif
	plan_begin();
#if defined(PTVK_SYS_N64)
	tell_link();
#endif
	W.on = T.on || getenv("PTVK_METER") || option_is(KEY_METER, "enabled");
	W.who = pthread_self();
	if (mode != FRONTEND)
		tell_format();
}
RETRO_API bool retro_load_game(const struct retro_game_info *g)
{
	bool (*f)(const struct retro_game_info *) = (bool (*)(const struct retro_game_info *))sym("retro_load_game");
#if defined(PTVK_SYS_N64)
	pt_no_copies = 0;
	read_cartridge(g);
#endif
	trace_begin(g);
	say_too = T.on ? trace_v : NULL;
	STEP("choosing how to draw");
	prepare();
	STEP("the emulator loads the game");
#ifdef PTVK_GL
	if (!f)
		return false;
	if (!begin(f(g))) {
		if (!gl_refused || mode == PLAIN)
			return false;
		tell(WHAT ": the frontend has no OpenGL, drawing with the processor (slow)");
		mode = UNDECIDED;
		prepare();
		if (!f(g))
			return false;
	}
#else
	if (!f || !begin(f(g)))
		return false;
#endif
	STEP("the game is loaded");
	faults_note();
	meter_begin(g);
#if defined(PTVK_SYS_N64)
	pace_begin();
#endif
	smooth_begin();
	return true;
}
RETRO_API bool retro_load_game_special(unsigned t, const struct retro_game_info *g, size_t n)
{
	bool (*f)(unsigned, const struct retro_game_info *, size_t) = (bool (*)(unsigned, const struct retro_game_info *, size_t))sym("retro_load_game_special");
	prepare();
	if (!f || !begin(f(t, g, n)))
		return false;
	smooth_begin();
	return true;
}
RETRO_API void retro_unload_game(void)
{
	void (*f)(void) = (void (*)(void))sym("retro_unload_game");
	STEP("closing the game");
	ahead_end();
	faults_back();	/* (the emulator takes its own away) */
	fault_have[0] = fault_have[1] = false;
	meter_end();
	if (B.drawn)
		plan_worked();
	B.drawn = 0;
#ifdef PTVK_OWN_GL
	gl_stop(f);
	f = NULL;
	mode = UNDECIDED;	/* the next game opens another context */
#else
	vk_stop();
#endif
	V.wanted = false;
	hw = (struct retro_hw_render_callback){ 0 };
	neg = NULL;
	if (f)
		f();
	say_too = NULL;
	trace_end();
}
static void trace_closed(void) { say_too = NULL; trace_end(); }
