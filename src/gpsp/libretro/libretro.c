

#ifndef _GNU_SOURCE
#define _GNU_SOURCE /* dladdr (pt_corename.h) */
#endif
#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include <streams/file_stream.h>
#include <compat/strl.h>
#include <libretro.h>

#include "../common.h"
#include "../memmap.h"
#include "libretro_core_options.h"
#include "twin_host.h"
#include "pt_corename.h"
#if defined(MMAP_JIT_CACHE)
#include "memmap.h"
#endif
#include "replica_net.h"
#include "phone_room.h"
#include <time.h>
bool pt_protected(void);
void pt_notice(int kind);
bool pt_unlink_for(const char *what);
enum { PTN_ON, PTN_UNAVAILABLE, PTN_RESTORED };

#include "../gba_memory.h"
#include "../gba_cc_lut.h"
#include "pt_policy.h"

#if defined(VITA) && defined(HAVE_DYNAREC)
#include <psp2/kernel/sysmem.h>
static int translation_caches_inited = 0;
static inline int align(int x, int n) {
  return (((x >> n) + 1) << n );
}

#define FOUR_KB_ALIGN(x) align(x, 12)
#define MB_ALIGN(x) align(x, 20)

int _newlib_vm_size_user = ROM_TRANSLATION_CACHE_SIZE +
                           RAM_TRANSLATION_CACHE_SIZE; 

int getVMBlock();

#endif

#if defined(_3DS)
void* linearMemAlign(size_t size, size_t alignment);
void linearFree(void* mem);
#if defined(HAVE_DYNAREC)
#include <malloc.h>
#include "3ds/3ds_utils.h"
#define MEMOP_PROT   6
#define MEMOP_MAP 4
#define MEMOP_UNMAP 5
int32_t svcDuplicateHandle(uint32_t* out, uint32_t original);
int32_t svcCloseHandle(uint32_t handle);
int32_t svcControlProcessMemory(uint32_t process, void* addr0, void* addr1, uint32_t size, uint32_t type, uint32_t perm);
static int translation_caches_inited = 0;
#endif
#endif

#ifndef MAX_PATH
#define MAX_PATH (512)
#endif

// Usually 59.72750057 Hz, unless GBC_RATE is overclocked (for 60FPS)
#define GBA_FPS ((float) GBC_BASE_RATE) / (308 * 228 * 4)

static s16 *audio_sample_buffer        = NULL;
static float audio_samples_per_frame   = 0.0f;
static float audio_samples_accumulator = 0.0f;

/* Apply the gpsp_sound_rate core option. reinit_env is non-NULL only for
 * mid-session changes (retro_run variable check), where issuing
 * RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO is legal; at load time the new rate
 * is picked up by the normal av_info and buffer init paths. */
#ifdef PT_BENCH
/* Private host benchmark (tools/hostbench): per-instance switches. video: 1 = render every frame,
 * 0 = never render, 2 = render every other frame. audio_off: skip the PSG / Direct Sound mixing and the
 * output resampling (the bench approximation of "guest sound off": SOUNDCNT_X channel flags then read 0). */
int pt_bench_video = 1;
int pt_bench_audio_off = 0;
static unsigned pt_bench_fc;
RETRO_API void retro_pt_bench_set(int video, int audio_off)
{
   pt_bench_video = video;
   pt_bench_audio_off = audio_off;
}
#endif

static void gpsp_apply_sound_rate(const char *value, retro_environment_t reinit_env)
{
   u32 new_bits = (value && !strcmp(value, "32768")) ? 15 : 16;
#ifdef PT_BENCH
   if (value && !strcmp(value, "16384"))
      new_bits = 14;
#endif

   if (new_bits == sound_freq_bits)
      return;

   sound_freq_bits = new_bits;
   sound_frequency = 1u << new_bits;
   audio_samples_per_frame   = (float)sound_frequency / (float)(GBA_FPS);
   audio_samples_accumulator = 0.0f;

   if (reinit_env)
   {
      struct retro_system_av_info av_info;
      render_gbc_sound();          /* drain pending ticks at the old rate */
      sound_frequency_changed();   /* recompute all derived steps */
      sound_flush_ring();
      retro_get_system_av_info(&av_info);
      reinit_env(RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO, &av_info);
   }
}

/* Workaround for a RetroArch audio driver
 * limitation: a maximum of 1024 frames
 * can be written per call of audio_batch_cb() */
#define AUDIO_BATCH_FRAMES_MAX 1024

/* Maximum number of consecutive frames that
 * can be skipped */
#define FRAMESKIP_MAX 30

u32 skip_next_frame                          = 0;
bool suppress_video_output;
static frameskip_type current_frameskip_type = no_frameskip;
static u32 frameskip_threshold               = 0;
static u32 frameskip_interval                = 0;
static u32 frameskip_counter                 = 0;
static bool audio_buff_active                = false;
static unsigned audio_buff_occupancy         = 0;
static bool audio_buff_underrun              = false;
static unsigned audio_latency                = 0;
static bool update_audio_latency             = false;
static bios_type selected_bios               = auto_detect;

static retro_log_printf_t log_cb;
static retro_video_refresh_t video_cb;
static retro_audio_sample_batch_t audio_batch_cb;
static retro_input_poll_t input_poll_cb;
static retro_environment_t environ_cb;
static retro_set_rumble_state_t rumble_cb;

struct retro_perf_callback perf_cb;

int dynarec_enable;
boot_mode selected_boot_mode = boot_game;
int sprite_limit = 1;

static int rtc_mode = FEAT_AUTODETECT;
static int rumble_mode = FEAT_AUTODETECT;
static int serial_setting = SERIAL_MODE_AUTO;
/* PixelTether: "Two local GBAs" was selected / this is the hidden copy. */
static bool twin_requested = false;
/* ... with the Wireless Adapter method ("rfu_twin") instead of the cable. */
static bool twin_rfu_method = false;
/* "Start Link Connection": last value seen; any change triggers a connect */
static char link_connect_last[16] = "ready";
static bool twin_is_shadow = false;

u32 idle_loop_target_pc = 0xFFFFFFFF;
u32 translation_gate_target_pc[MAX_TRANSLATION_GATES];
u32 translation_gate_targets = 0;

static u16 *gba_screen_pixels_prev = NULL;
static u16 *gba_processed_pixels   = NULL;

static void (*video_post_process)(void) = NULL;
static bool post_process_cc  = false;
static bool post_process_mix = false;

static void error_msg(const char* text)
{
   if (log_cb)
      log_cb(RETRO_LOG_ERROR, "[gpSP]: %s\n", text);
}

static void info_msg(const char* text)
{
   if (log_cb)
      log_cb(RETRO_LOG_INFO, "[gpSP]: %s\n", text);
}

static void show_warning_message(const char* text, unsigned durationms) {
  unsigned ifversion = 0;
  if (!environ_cb(RETRO_ENVIRONMENT_GET_MESSAGE_INTERFACE_VERSION, &ifversion) || ifversion >= 1) {
    /* Use the new API to display messages */
    struct retro_message_ext msg = {
      .msg = text, .duration = durationms,
      .priority = 2, .level = RETRO_LOG_WARN,
      .target = RETRO_MESSAGE_TARGET_ALL,
      .type = RETRO_MESSAGE_TYPE_NOTIFICATION,
      .progress = -1,
    };
    environ_cb(RETRO_ENVIRONMENT_SET_MESSAGE_EXT, &msg);
  }
  else {
    struct retro_message msg = {.msg = text, .frames = durationms / 17};
    environ_cb(RETRO_ENVIRONMENT_SET_MESSAGE, &msg);
  }
}

/* Frameskip START */

static void audio_buff_status_cb(
      bool active, unsigned occupancy, bool underrun_likely)
{
   audio_buff_active    = active;
   audio_buff_occupancy = occupancy;
   audio_buff_underrun  = underrun_likely;
}

static void init_frameskip(void)
{
   if (current_frameskip_type == no_frameskip)
   {
      environ_cb(RETRO_ENVIRONMENT_SET_AUDIO_BUFFER_STATUS_CALLBACK, NULL);
      audio_latency = 0;
   }
   else
   {
      bool calculate_audio_latency = true;

      if (current_frameskip_type == fixed_interval_frameskip)
         environ_cb(RETRO_ENVIRONMENT_SET_AUDIO_BUFFER_STATUS_CALLBACK, NULL);
      else
      {
         struct retro_audio_buffer_status_callback buff_status_cb;
         buff_status_cb.callback = audio_buff_status_cb;

         if (!environ_cb(RETRO_ENVIRONMENT_SET_AUDIO_BUFFER_STATUS_CALLBACK, &buff_status_cb))
         {
            error_msg("Frameskip disabled - frontend does not support audio buffer status monitoring");

            audio_buff_active       = false;
            audio_buff_occupancy    = 0;
            audio_buff_underrun     = false;
            audio_latency           = 0;
            calculate_audio_latency = false;
         }
      }

      if (calculate_audio_latency)
      {
         /* Frameskip is enabled - increase frontend
          * audio latency to minimise potential
          * buffer underruns */
         float frame_time_msec = 1000.0f / ((float) GBA_FPS);

         /* Set latency to 6x current frame time... */
         audio_latency = (unsigned)((6.0f * frame_time_msec) + 0.5f);

         /* ...then round up to nearest multiple of 32 */
         audio_latency = (audio_latency + 0x1F) & ~0x1F;
      }

   }

   update_audio_latency = true;
   frameskip_counter    = 0;
}

/* Frameskip END */

/* Video post processing START */

/* Note: This code is intentionally W.E.T.
 * (Write Everything Twice). These functions
 * are performance critical, and we cannot
 * afford to do unnecessary comparisons/switches
 * inside the inner for loops */

static void video_post_process_cc(void)
{
   const uint16_t *src = gba_screen_pixels;
   uint16_t       *dst = gba_processed_pixels;
   const size_t    npx = GBA_SCREEN_HEIGHT * GBA_SCREEN_PITCH;
   size_t i;

   for (i = 0; i < npx; i++)
   {
      uint16_t src_color = src[i];

      /* Convert colour to RGB555 and perform lookup */
      dst[i] = gba_cc_lut[((src_color & 0xFFC0) >> 1) | (src_color & 0x1F)];
   }
}

static void video_post_process_mix(void)
{
   /* Flat loop: pitch equals width so the row-stride bookkeeping in
    * the original two-level form was bookkeeping for no actual stride
    * mismatch.  Compilers can vectorize the flat loop more aggressively;
    * on ARM Cortex-A it makes a measurable difference at -O2.  After the
    * mix we used to memcpy(prev, curr, 75 KB) so the next frame's mix
    * could read the previous frame; that copy is now elided by swapping
    * the two buffer pointers - after the swap, gba_screen_pixels points
    * to what was the prev buffer (about to be overwritten by the next
    * scanline-render pass), and gba_screen_pixels_prev points at the
    * just-rendered frame.  Saves ~4.5 MB/s of memory bandwidth at 60 fps
    * with mix enabled. */
   const uint16_t *src_curr = gba_screen_pixels;
   const uint16_t *src_prev = gba_screen_pixels_prev;
   uint16_t       *dst      = gba_processed_pixels;
   const size_t    npx      = GBA_SCREEN_HEIGHT * GBA_SCREEN_PITCH;
   size_t i;

   for (i = 0; i < npx; i++)
   {
      uint16_t rgb_curr = src_curr[i];
      uint16_t rgb_prev = src_prev[i];

      /* Mix colours:
       *   http://blargg.8bitalley.com/info/rgb_mixing.html */
      dst[i] = (rgb_curr + rgb_prev + ((rgb_curr ^ rgb_prev) & 0x821)) >> 1;
   }

   /* Swap curr/prev: the just-rendered frame becomes prev for next time,
    * and the previous prev (now stale and about to be overwritten by the
    * next render pass) becomes the new render target.  Equivalent to the
    * old 'memcpy(prev, curr, GBA_SCREEN_BUFFER_SIZE)' but without the
    * copy.  Safe because the scanline renderer fully overwrites every
    * pixel of gba_screen_pixels before any read (fill_line_background
    * runs first per scanline) - no read-before-write hazard on the
    * post-swap buffer. */
   {
      u16 *t = gba_screen_pixels;
      gba_screen_pixels = gba_screen_pixels_prev;
      gba_screen_pixels_prev = t;
   }
}

static void video_post_process_cc_mix(void)
{
   /* See video_post_process_mix for the loop-flatten + buffer-swap
    * rationale.  Same shape, plus the gba_cc_lut colour-correction
    * lookup on the mixed value. */
   const uint16_t *src_curr = gba_screen_pixels;
   const uint16_t *src_prev = gba_screen_pixels_prev;
   uint16_t       *dst      = gba_processed_pixels;
   const size_t    npx      = GBA_SCREEN_HEIGHT * GBA_SCREEN_PITCH;
   size_t i;

   for (i = 0; i < npx; i++)
   {
      uint16_t rgb_curr = src_curr[i];
      uint16_t rgb_prev = src_prev[i];

      uint16_t rgb_mix  = (rgb_curr + rgb_prev + ((rgb_curr ^ rgb_prev) & 0x821)) >> 1;

      /* Convert colour to RGB555 and perform lookup */
      dst[i] = gba_cc_lut[((rgb_mix & 0xFFC0) >> 1) | (rgb_mix & 0x1F)];
   }

   {
      u16 *t = gba_screen_pixels;
      gba_screen_pixels = gba_screen_pixels_prev;
      gba_screen_pixels_prev = t;
   }
}

static void init_post_processing(void)
{
   video_post_process = NULL;

   /* If post processing is disabled, return
    * immediately */
   if (!post_process_cc && !post_process_mix)
      return;

   /* Initialise output buffer, if required */
   if (!gba_processed_pixels &&
       (post_process_cc || post_process_mix))
   {
#ifdef _3DS
      gba_processed_pixels = (u16*)linearMemAlign(GBA_SCREEN_BUFFER_SIZE, 128);
#else
      gba_processed_pixels = (u16*)malloc(GBA_SCREEN_BUFFER_SIZE);
#endif

      if (!gba_processed_pixels)
         return;

      memset(gba_processed_pixels, 0xFFFF, GBA_SCREEN_BUFFER_SIZE);
   }

   /* Initialise 'history' buffer, if required.  If this alloc fails we
    * must NOT fall through to the mix-variant assignment below: those
    * functions dereference gba_screen_pixels_prev unconditionally.
    * Leave the user setting (post_process_mix) intact - the failure
    * may be transient - but skip the function-pointer assignment for
    * the mix path so video_run keeps working. */
   if (!gba_screen_pixels_prev &&
       post_process_mix)
   {
      gba_screen_pixels_prev = (u16*)malloc(GBA_SCREEN_BUFFER_SIZE);

      if (!gba_screen_pixels_prev && log_cb)
         log_cb(RETRO_LOG_WARN,
                "Failed to allocate frame history buffer; disabling mix component of post-processing this run\n");
      else if (gba_screen_pixels_prev)
         memset(gba_screen_pixels_prev, 0xFFFF, GBA_SCREEN_BUFFER_SIZE);
   }

   /* Assign post processing function.  Treat post_process_mix as
    * effectively false if the history buffer is missing. */
   {
      bool mix_active = post_process_mix && (gba_screen_pixels_prev != NULL);

      if (post_process_cc && mix_active)
         video_post_process = video_post_process_cc_mix;
      else if (post_process_cc)
         video_post_process = video_post_process_cc;
      else if (mix_active)
         video_post_process = video_post_process_mix;
   }
}

/* Video post processing END */

/* Fast forward override */
void set_fastforward_override(bool fastforward)
{
   struct retro_fastforwarding_override ff_override;

   if (!libretro_supports_ff_override)
      return;

   ff_override.ratio        = -1.0f;
   ff_override.notification = true;

   if (fastforward)
   {
      ff_override.fastforward    = true;
      ff_override.inhibit_toggle = true;
   }
   else
   {
      ff_override.fastforward    = false;
      ff_override.inhibit_toggle = false;
   }

#ifdef GPSP_TWIN
   if (!twin_is_shadow && phone_room_active())
   {                               /* phone room: fast forward inhibited for the whole session */
      ff_override.fastforward    = false;
      ff_override.inhibit_toggle = true;
   }
   else
#endif
   if (pt_protected() && ff_override.fastforward)
   {                               /* linked: no fast forward at all */
      pt_notice(PTN_UNAVAILABLE);
      ff_override.fastforward    = false;
      ff_override.inhibit_toggle = true;
   }
   environ_cb(RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE, &ff_override);
}

static void audio_run(void)
{
   s16 *audio_buffer_ptr;
   u32 samples_to_read;
   u32 samples_produced;

   /* If retro_init's malloc failed we still get called every frame;
    * skip the work in that case rather than write through NULL. */
   if (!audio_sample_buffer)
      return;
#ifdef PT_BENCH
   if (pt_bench_audio_off)
      return;
#endif

   /* audio_samples_per_frame is decimal;
    * get integer component */
   samples_to_read = (u32)audio_samples_per_frame;

   /* Account for fractional component */
   audio_samples_accumulator += audio_samples_per_frame -
         (float)samples_to_read;

   if (audio_samples_accumulator >= 1.0f)
   {
      samples_to_read++;
      audio_samples_accumulator -= 1.0f;
   }

   samples_produced = sound_read_samples(audio_sample_buffer, samples_to_read);

   /* Workaround for a RetroArch audio driver
    * limitation: a maximum of 1024 frames
    * can be written per call of audio_batch_cb(),
    * so we have to send samples in chunks */
   audio_buffer_ptr = audio_sample_buffer;
   while (samples_produced > 0)
   {
      u32 samples_to_write = (samples_produced > AUDIO_BATCH_FRAMES_MAX) ?
            AUDIO_BATCH_FRAMES_MAX : samples_produced;

      audio_batch_cb(audio_buffer_ptr, samples_to_write);

      samples_produced -= samples_to_write;
      audio_buffer_ptr += samples_to_write << 1;
   }
}

static void video_run(void)
{
   u16 *gba_screen_pixels_buf = gba_screen_pixels;

   if (skip_next_frame)
   {
      video_cb(NULL, GBA_SCREEN_WIDTH, GBA_SCREEN_HEIGHT,
            GBA_SCREEN_PITCH * 2);
      return;
   }

   if (video_post_process)
   {
      video_post_process();
      gba_screen_pixels_buf = gba_processed_pixels;
   }

   video_cb(gba_screen_pixels_buf, GBA_SCREEN_WIDTH, GBA_SCREEN_HEIGHT,
            GBA_SCREEN_PITCH * 2);
}

// Netplay (Netpacket) interface

u32 netplay_num_clients = 0, netplay_client_id = 0;
static retro_netpacket_send_t netpacket_send_fn_ptr = NULL;
static retro_netpacket_poll_receive_t netpacket_pollrcv_fn_ptr = NULL;

void netpacket_poll_receive() {
  if (netpacket_pollrcv_fn_ptr)
    netpacket_pollrcv_fn_ptr();
}

void netpacket_send(uint16_t client_id, const void *buf, size_t len) {
  /* PixelTether: Wireless Adapter over the twin link (twin_link.c). */
  if (twin_rfu_send(client_id, buf, len))
    return;
  // Force all packets to be flushed ASAP, to minimize latency.
  if (netpacket_send_fn_ptr)
    netpacket_send_fn_ptr(RETRO_NETPACKET_RELIABLE | RETRO_NETPACKET_FLUSH_HINT, buf, len, client_id);
}

u64 netpacket_time_usec(void) {
  return (u64)perf_cb.get_time_usec();
}

static void netpacket_start(uint16_t client_id, retro_netpacket_send_t send_fn, retro_netpacket_poll_receive_t poll_receive_fn) {
  seriallink_reset();
  netpacket_send_fn_ptr = send_fn;
  netpacket_pollrcv_fn_ptr = poll_receive_fn;
  netplay_num_clients = 0;
  netplay_client_id = client_id;
}

// Netplay session ends.
static void netpacket_stop() {
  seriallink_reset();
  netpacket_send_fn_ptr = NULL;
  netpacket_pollrcv_fn_ptr = NULL;
}

static void netpacket_receive(const void* buf, size_t len, uint16_t client_id) {
  switch (serial_mode) {
  case SERIAL_MODE_RFU:
    rfu_net_receive(buf, len, client_id);
    break;
  case SERIAL_MODE_SERIAL_POKE:
    serialpoke_net_receive(buf, len, client_id);
    break;
  case SERIAL_MODE_SERIAL_AW1:
  case SERIAL_MODE_SERIAL_AW2:
    serialaw_net_receive(buf, len, client_id);
    break;
  case SERIAL_MODE_SERIAL_GENERIC:
    seriallink_net_receive(buf, len, client_id);
    break;
  };
}

// Ensure we do not have too many clients for the type of connection used.
static bool netpacket_connected(uint16_t client_id) {
  const uint8_t maxpl[] = {
     0,                        // SERIAL_MODE_DISABLED
     0,                        // SERIAL_MODE_GBP
     MAX_RFU_NETPLAYERS,       // SERIAL_MODE_RFU
     MAX_SERMULT_NETPLAYERS,   // SERIAL_MODE_SERIAL_POKE
     MAX_SERMULT_NETPLAYERS,   // SERIAL_MODE_SERIAL_AW1
     MAX_SERMULT_NETPLAYERS,   // SERIAL_MODE_SERIAL_AW2
     0,                        // SERIAL_MODE_AUTO
     MAX_SERMULT_NETPLAYERS,   // SERIAL_MODE_SERIAL_GENERIC
     0,                        // SERIAL_MODE_SERIAL_TWIN (no netplay peers)
  };
  const u32 max_clients = maxpl[serial_mode] - 1U;

  if (netplay_num_clients >= max_clients)
    return false;

  netplay_num_clients++;
  return true;
}

static void netpacket_disconnected(uint16_t client_id) {
  seriallink_peer_gone(client_id);
  netplay_num_clients--;
}

const struct retro_netpacket_callback netpacket_iface = {
  netpacket_start,          /* start */
  netpacket_receive,        /* receive */
  netpacket_stop,           /* stop */
  NULL,                     /* poll */
  netpacket_connected,      /* connected */
  netpacket_disconnected,   /* disconnected */
  GPSP_NETPACKET_VERSION,   /* core version char* */
};


#ifdef PERF_TEST

extern struct retro_perf_callback perf_cb;

#define RETRO_PERFORMANCE_INIT(X) \
   static struct retro_perf_counter X = {#X}; \
   do { \
      if (!(X).registered) \
         perf_cb.perf_register(&(X)); \
   } while(0)

#define RETRO_PERFORMANCE_START(X) perf_cb.perf_start(&(X))
#define RETRO_PERFORMANCE_STOP(X) perf_cb.perf_stop(&(X))
#else
#define RETRO_PERFORMANCE_INIT(X)
#define RETRO_PERFORMANCE_START(X)
#define RETRO_PERFORMANCE_STOP(X)

#endif

/* "gpSP PixelTether" from our own file (gpsp_pixeltether_libretro.so), stock "gpSP" when running as the
 * replaced stock file (gpsp_libretro.so); see pt_corename.h */
#define PT_OWN_NAME GPSP_NAME " PixelTether"
static const char *pt_core_name(void)
{
   return pt_corename_resolve(GPSP_NAME, PT_OWN_NAME, (void*)&pt_core_name); /* static: not interposable */
}

void retro_get_system_info(struct retro_system_info* info)
{
   info->library_name = pt_core_name();
 #ifdef GIT_VERSION
   info->library_version = GPSP_VERSION "-" GIT_VERSION;
 #else
   info->library_version = GPSP_VERSION;
 #endif
   info->need_fullpath = true;
   info->block_extract = false;
   info->valid_extensions = "gba|bin|agb|gbz|u1" ;
}


void retro_get_system_av_info(struct retro_system_av_info* info)
{
   info->geometry.base_width = GBA_SCREEN_WIDTH;
   info->geometry.base_height = GBA_SCREEN_HEIGHT;
   info->geometry.max_width = GBA_SCREEN_WIDTH;
   info->geometry.max_height = GBA_SCREEN_HEIGHT;
   info->geometry.aspect_ratio = 3.0f / 2.0f;
   info->timing.fps = ((float) GBA_FPS);
   info->timing.sample_rate = sound_frequency;
}

void retro_init(void)
{
   u32 audio_sample_buffer_size;
   audio_samples_per_frame   = (float)sound_frequency / (float)(GBA_FPS);
   audio_samples_accumulator = 0.0f;
   audio_sample_buffer_size  = (((u32)((float)(GBA_SOUND_FREQUENCY) / (float)(GBA_FPS))) + 1) * 2;
   audio_sample_buffer       = (s16*)malloc(audio_sample_buffer_size * sizeof(s16));
   if (!audio_sample_buffer)
   {
      if (log_cb)
         log_cb(RETRO_LOG_ERROR,
                "Failed to allocate audio sample buffer (%u bytes)\n",
                (unsigned)(audio_sample_buffer_size * sizeof(s16)));
      /* Continue: audio_run() now guards against this NULL and the
       * frontend just runs silent.  Better than failing retro_init
       * outright on memory-constrained targets where a small audio
       * allocation may fail but the rest of the core still works. */
   }

#if defined(HAVE_DYNAREC)
  #if defined(MMAP_JIT_CACHE)
   rom_translation_cache = map_jit_block(ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE);
   if (rom_translation_cache)
      ram_translation_cache = &rom_translation_cache[ROM_TRANSLATION_CACHE_SIZE];
   else if (log_cb)
      /* No usable block within branch range of the text segment (or
       * RWX denied, e.g. hardened runtimes without a JIT entitlement).
       * check_variables pins dynarec_enable to 0 in this case and the
       * core runs on the interpreter. */
      log_cb(RETRO_LOG_ERROR,
             "Failed to map the JIT translation cache; "
             "falling back to the interpreter\n");
  #elif defined(_3DS)
   if (__ctr_svchax && !translation_caches_inited)
   {
      uint32_t currentHandle;
      check_rosalina();
      
      rom_translation_cache_ptr  = memalign(0x1000, ROM_TRANSLATION_CACHE_SIZE);
      ram_translation_cache_ptr  = memalign(0x1000, RAM_TRANSLATION_CACHE_SIZE);

      svcDuplicateHandle(&currentHandle, 0xFFFF8001);
      svcControlProcessMemory(currentHandle,
                              rom_translation_cache, rom_translation_cache_ptr,
                              ROM_TRANSLATION_CACHE_SIZE, MEMOP_MAP, 0b111);
      svcControlProcessMemory(currentHandle,
                              ram_translation_cache, ram_translation_cache_ptr,
                              RAM_TRANSLATION_CACHE_SIZE, MEMOP_MAP, 0b111);
      svcCloseHandle(currentHandle);
      rom_translation_ptr = rom_translation_cache;
      ram_translation_ptr = ram_translation_cache;
      ctr_flush_invalidate_cache();
      translation_caches_inited = 1;
   }
  #elif defined(VITA)
   if(!translation_caches_inited){
      void* currentHandle;

      sceBlock = getVMBlock();
      
      if (sceBlock < 0)
      {
        return;
      }

      // get base address
      int ret = sceKernelGetMemBlockBase(sceBlock, &currentHandle);
      if (ret < 0)
      {
        return;
      }

      rom_translation_cache  = (u8*)currentHandle;
      ram_translation_cache  = rom_translation_cache + ROM_TRANSLATION_CACHE_SIZE;
      rom_translation_ptr = rom_translation_cache;
      ram_translation_ptr = ram_translation_cache;
      sceKernelOpenVMDomain();
      translation_caches_inited = 1;
    }
  #endif
#endif

   init_gamepak_buffer();
   init_sound();

   if(!gba_screen_pixels)
#ifdef _3DS
      gba_screen_pixels = (uint16_t*)linearMemAlign(GBA_SCREEN_BUFFER_SIZE, 128);
#else
      gba_screen_pixels = (uint16_t*)malloc(GBA_SCREEN_BUFFER_SIZE);
#endif

   /* gba_screen_pixels is dereferenced unconditionally by both the
    * renderer (writes from update_scanline) and the post-process /
    * video_cb hand-off in video_run.  A NULL here means we cannot
    * safely run a single frame.  Log loudly; load_game will return
    * the failure to the frontend so the core unloads cleanly. */
   if (!gba_screen_pixels && log_cb)
      log_cb(RETRO_LOG_ERROR,
             "Failed to allocate frame buffer (%u bytes); core will refuse to load content\n",
             (unsigned)GBA_SCREEN_BUFFER_SIZE);

   libretro_supports_bitmasks = false;
   if (environ_cb(RETRO_ENVIRONMENT_GET_INPUT_BITMASKS, NULL))
      libretro_supports_bitmasks = true;

   libretro_supports_ff_override = false;
   if (environ_cb(RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE, NULL))
      libretro_supports_ff_override = true;

   // This interface is actually optional
   environ_cb(RETRO_ENVIRONMENT_SET_NETPACKET_INTERFACE, (void*)&netpacket_iface);

   current_frameskip_type = no_frameskip;
   frameskip_threshold    = 0;
   frameskip_interval     = 0;
   frameskip_counter      = 0;
   audio_buff_active      = false;
   audio_buff_occupancy   = 0;
   audio_buff_underrun    = false;
   audio_latency          = 0;
   update_audio_latency   = false;
   selected_bios          = auto_detect;
   selected_boot_mode     = boot_game;
}

static void pt_free_saved_bios(void);
static u8 *twin_hash_scratch;
void retro_deinit(void)
{
#ifdef GPSP_TWIN
   if (!twin_is_shadow) {
      phone_room_stop("frontend closed", false);
      replica_stop("frontend closed");
      twin_host_close(NULL);
   }
#endif
   perf_cb.perf_log();
   memory_term();

#if defined(MMAP_JIT_CACHE) && defined(HAVE_DYNAREC)
   if (rom_translation_cache)
      unmap_jit_block(rom_translation_cache, ROM_TRANSLATION_CACHE_SIZE + RAM_TRANSLATION_CACHE_SIZE);
#endif
#if defined(_3DS) && defined(HAVE_DYNAREC)

   if (__ctr_svchax && translation_caches_inited)
   {
      uint32_t currentHandle;
      svcDuplicateHandle(&currentHandle, 0xFFFF8001);
      svcControlProcessMemory(currentHandle,
                              rom_translation_cache, rom_translation_cache_ptr,
                              ROM_TRANSLATION_CACHE_SIZE, MEMOP_UNMAP, 0b111);
      svcControlProcessMemory(currentHandle,
                              ram_translation_cache, ram_translation_cache_ptr,
                              RAM_TRANSLATION_CACHE_SIZE, MEMOP_UNMAP, 0b111);
      svcCloseHandle(currentHandle);
      free(rom_translation_cache_ptr);
      free(ram_translation_cache_ptr);
      translation_caches_inited = 0;
   }
#endif

#if defined(VITA) && defined(HAVE_DYNAREC)
    if(translation_caches_inited){
        translation_caches_inited = 0;
    }
#endif

#ifdef _3DS
   linearFree(gba_screen_pixels);
   if (gba_processed_pixels)
      linearFree(gba_processed_pixels);
#else
   free(gba_screen_pixels);
   if (gba_processed_pixels)
      free(gba_processed_pixels);
#endif
   if (gba_screen_pixels_prev)
      free(gba_screen_pixels_prev);

   gba_screen_pixels      = NULL;
   gba_processed_pixels   = NULL;
   gba_screen_pixels_prev = NULL;
   video_post_process     = NULL;
   post_process_cc        = false;
   post_process_mix       = false;

   if (audio_sample_buffer)
      free(audio_sample_buffer);

   audio_sample_buffer       = NULL;
   audio_samples_per_frame   = 0.0f;
   audio_samples_accumulator = 0.0f;

   /* PixelTether: the hidden copy is deinit'ed every session */
   free(twin_hash_scratch);
   twin_hash_scratch = NULL;
   pt_free_saved_bios();
}

static retro_time_t retro_perf_dummy_get_time_usec() { return 0; }
static retro_perf_tick_t retro_perf_dummy_get_counter() { return 0; }
static uint64_t retro_perf_dummy_get_cpu_features() { return 0; }
static void retro_perf_dummy_log() {}
static void retro_perf_dummy_counter(struct retro_perf_counter *counter) {};

void retro_set_environment(retro_environment_t cb)
{
   struct retro_log_callback log;
   struct retro_vfs_interface_info vfs_iface_info;

   environ_cb = cb;

   if (environ_cb(RETRO_ENVIRONMENT_GET_LOG_INTERFACE, &log))
      log_cb = log.log;
   else
      log_cb = NULL;

   perf_cb = (struct retro_perf_callback){
      retro_perf_dummy_get_time_usec,
      retro_perf_dummy_get_counter,
      retro_perf_dummy_get_cpu_features,
      retro_perf_dummy_counter,
      retro_perf_dummy_counter,
      retro_perf_dummy_counter,
      retro_perf_dummy_log,
   };
   environ_cb(RETRO_ENVIRONMENT_GET_PERF_INTERFACE, &perf_cb);

   vfs_iface_info.required_interface_version = 2;
   vfs_iface_info.iface                      = NULL;
   if (environ_cb(RETRO_ENVIRONMENT_GET_VFS_INTERFACE, &vfs_iface_info))
      filestream_vfs_init(&vfs_iface_info);

   libretro_set_core_options(environ_cb);
}

void retro_set_video_refresh(retro_video_refresh_t cb)
{
   video_cb = cb;
}

void retro_set_audio_sample(retro_audio_sample_t cb) { }

void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb)
{
   audio_batch_cb = cb;
}

void retro_set_input_poll(retro_input_poll_t cb)
{
   input_poll_cb = cb;
}

/* ---- Cable Link Session Protection ------------------------------------ */
/* While two GBAs are linked, nothing may change one side's emulated state or
 * timing unilaterally. What the core can enforce itself:
 *  - fast forward: inhibited through SET_FASTFORWARDING_OVERRIDE;
 *  - frontend save/load state, undo, rewind, run-ahead, preemptive frames,
 *    auto save/load state: retro_serialize/retro_unserialize refuse;
 *  - cheats and reset: ignored;
 *  - emulation-affecting core options: frozen until the link ends;
 *  - slow motion, frame stepping, rewinding (or fast forward if the frontend
 *    ignored the override), seen through GET_THROTTLE_STATE: the link is ended
 *    safely on both consoles (the core cannot block them).
 * Pause / the quick menu stop retro_run: the existing 400 ms rule ends the
 * link (intentional). In-game saves (SRAM/Flash/EEPROM) are never blocked. */
static bool pt_prot_on, pt_prot_replica;
static int64_t pt_notice_us[3];

static int64_t pt_now_us(void)
{
   struct timespec ts;
   clock_gettime(CLOCK_MONOTONIC, &ts);
   return (int64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

void pt_notice(int kind)
{
   static const char *en[] = { "Cable Link protection enabled.",
      "This function is unavailable during Cable Link.",
      "Cable Link disconnected. Normal controls restored." };
   static const char *es[] = { "Protección Cable Link activada.",
      "Esta función no está disponible durante Cable Link.",
      "Cable Link desconectado. Funciones normales restauradas." };
   unsigned lang = 0;
   int64_t t = pt_now_us();
   if (kind < 0 || kind > 2)
      return;
   if (pt_notice_us[kind] && t - pt_notice_us[kind] < 3000000)
      return;                                   /* no per-frame spam */
   pt_notice_us[kind] = t;
   if (getenv("PIXELTETHER_DEBUG"))
      fprintf(stderr, "[protect] notice %d\n", kind);
   if (!environ_cb)
      return;
   environ_cb(RETRO_ENVIRONMENT_GET_LANGUAGE, &lang);
   {
      struct retro_message m = { lang == RETRO_LANGUAGE_SPANISH ? es[kind] : en[kind], 180 };
      environ_cb(RETRO_ENVIRONMENT_SET_MESSAGE, &m);
   }
}

static bool pt_conv_linked(void)
{
   return netpacket_send_fn_ptr && serial_mode != SERIAL_MODE_DISABLED &&
          serial_mode != SERIAL_MODE_GBP && serial_mode != SERIAL_MODE_SERIAL_TWIN;
}

static bool pt_replica_linked(void)
{
#ifdef GPSP_TWIN
   return !twin_is_shadow && (twin_host_active() || replica_session_protected());
#else
   return false;
#endif
}

/* Ends a wait for the other console (or a link) for a function of the frontend: see pt_blocked(). */
bool pt_unlink_for(const char *what)
{
#ifdef GPSP_TWIN
   if (phone_room_active())
   {
      char why[64];
      snprintf(why, sizeof(why), "frontend: %s", what);
      phone_room_stop(why, true);
      return true;
   }
   if (replica_waiting() && !pt_replica_linked())
   {                               /* waiting for the other console: cancel the wait */
      char why[64];
      snprintf(why, sizeof(why), "frontend: %s", what);
      replica_stop(why);           /* "Link cancelled", the game resumes */
      return true;
   }
   if (pt_replica_linked())
   {
      char why[64];
      snprintf(why, sizeof(why), "frontend: %s", what);
      replica_stop(why);
      twin_host_close(why);
      return true;
   }
#endif
   (void)what;
   pt_notice(PTN_UNAVAILABLE);
   return false;
}

bool pt_protected(void)
{
#ifdef GPSP_TWIN
   if (twin_is_shadow)
      return false;
   if (phone_room_active())
      return true;
   /* waiting for the other console after "Start Link Connection": frozen, no
    * fast-forward, savestates refused */
   if (replica_waiting())
      return true;
#endif
   return pt_replica_linked() || pt_conv_linked();
}

/* A game-altering frontend function: refused while linked. Waiting for the other console is not linked: the wait is cancelled and the
 * function runs. */
static uint8_t *pt_pre_snap;            /* the game when the link began: what a save state gets while linked */
static bool pt_waiting_only(void)
{
#ifdef GPSP_TWIN
   return !pt_replica_linked() && (replica_waiting() || phone_room_waiting());
#else
   return false;
#endif
}
static bool pt_blocked(const char *what)
{
   if (!pt_protected())
      return false;
   if (pt_waiting_only())
      return !pt_unlink_for(what);
   pt_notice(PTN_UNAVAILABLE);
   return true;
}

/* cheat calls made while linked: done when the link ends */
#define PT_CHEAT_QUEUE 256
static struct { unsigned index; bool on; char *code; } pt_cheat_q[PT_CHEAT_QUEUE];
static unsigned pt_cheat_n;
static bool pt_cheat_clear;
static void pt_cheats_later(void)
{
   unsigned i, n = pt_cheat_n;
   pt_cheat_n = 0;
   if (pt_cheat_clear)
      retro_cheat_reset();
   pt_cheat_clear = false;
   for (i = 0; i < n; i++)
   {
      retro_cheat_set(pt_cheat_q[i].index, pt_cheat_q[i].on, pt_cheat_q[i].code);
      free(pt_cheat_q[i].code);
      pt_cheat_q[i].code = NULL;
   }
}

static void pt_ff_inhibit(bool on)
{
   struct retro_fastforwarding_override o;
   if (!libretro_supports_ff_override || !environ_cb)
      return;
   o.ratio          = -1.0f;
   o.fastforward    = false;
   o.notification   = true;
   o.inhibit_toggle = on;
   environ_cb(RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE, &o);
}

/* Called at the start of every visible retro_run, before the replica may
 * snapshot the GBA: protection is in force before initial states are taken. */
static void pt_protect_tick(void)
{
   const bool on = pt_protected();
   if (on != pt_prot_on)
   {
      const bool phone =
#ifdef GPSP_TWIN
         !twin_is_shadow && phone_room_active();
#else
         false;
#endif
      pt_prot_on = on;
      pt_ff_inhibit(on);
      free(pt_pre_snap);
      pt_pre_snap = on ? (uint8_t *)calloc(1, GBA_STATE_MEM_SIZE) : NULL;
      if (pt_pre_snap)
         gba_save_state(pt_pre_snap);
      if (!on)
         pt_cheats_later();
      if (on)
      {
         pt_prot_replica = pt_replica_linked() || phone;
         if (!phone)
            pt_notice(PTN_ON);
      }
      else if (!pt_prot_replica)                /* the replica / phone room posts its own */
         pt_notice(PTN_RESTORED);
   }
}

void retro_set_controller_port_device(unsigned port, unsigned device) {}

void retro_reset(void)
{
   if (pt_blocked("reset"))
      return;
   reset_gba();
}

size_t retro_serialize_size(void)
{
   return GBA_STATE_MEM_SIZE;
}

bool retro_serialize(void* data, size_t size)
{
   if (size != GBA_STATE_MEM_SIZE)
      return false;
   /* Frontend save state / rewind / run-ahead while linked: refused (the game from before the link, where a refusal would stick).
    * PixelTether's own snapshots use retro_gpsp_twin_save, not this. Waiting for the other console: frozen, it is this game. */
   if (pt_protected() && !pt_waiting_only())
   {
      pt_notice(PTN_UNAVAILABLE);
      if (!pt_pre_snap)
         return false;
      memcpy(data, pt_pre_snap, GBA_STATE_MEM_SIZE);
      return pt_refusal_sticks();
   }

   memset (data,0, GBA_STATE_MEM_SIZE);
   gba_save_state(data);

   return true;
}

bool retro_unserialize(const void* data, size_t size)
{
   if (size != GBA_STATE_MEM_SIZE)
      return false;
   if (pt_blocked("state"))
      return false;

   return gba_load_state(data);
}

/* ---- PixelTether exports (present in every instance) ------------------ */

extern uint32_t (*gpsp_pad_hook)(uint32_t);

void retro_gpsp_twin_attach(void *port, unsigned side)
{
   twin_attach((struct twin_port *)port, side);
}

void retro_gpsp_twin_detach(void)
{
   twin_detach();
}

/* PixelTether linked-instances extension (pt_link_port.h): pt_host runs 2-4 GBAs in one process. */
RETRO_API void retro_pt_link_attach(void *port, unsigned side)
{
   pt_link_attach((struct pt_link_port *)port, side);
}

RETRO_API void retro_pt_link_detach(void)
{
   twin_detach();
}

/* Phone rooms (pt_host): transcripts, headless instances, link-aware state. */
RETRO_API void retro_pt_link_capture(void *buf, size_t size) { twin_tx_capture(buf, size); }
RETRO_API size_t retro_pt_link_captured(int *overflow) { return twin_tx_captured(overflow); }
RETRO_API void retro_pt_link_replay_attach(unsigned side, unsigned nsides) { twin_replay_attach(side, nsides); }
RETRO_API int retro_pt_link_feed(const void *data, size_t len) { return twin_tx_feed(data, len); }
RETRO_API size_t retro_pt_link_feed_status(int *err, uint64_t *records) { return twin_tx_pending(err, records); }
RETRO_API size_t retro_pt_link_state(void *buf, size_t size) { return twin_link_state(buf, size); }
RETRO_API bool retro_pt_link_state_set(const void *buf, size_t size) { return twin_link_state_set(buf, size); }
static int pt_headless;   /* phone instances: no pixels (OAM / affine state still advance) */
RETRO_API void retro_pt_headless(int on) { pt_headless = on != 0; }
RETRO_API unsigned retro_pt_link_abi(void) { return 2; }   /* bumped when the transcript / link rules change */
/* Build id: the same for every ABI built from one source tree (the phone runs the Android build of the
 * console's own source). tools/build_gpsp.sh writes pt_srcid.h (sha256 of the source tree, 12 hex). */
#if defined(__has_include)
#if __has_include("pt_srcid.h")
#include "pt_srcid.h"
#endif
#endif
#include "pt_version.h"
#ifndef PT_SRC_ID
#define PT_SRC_ID "dev"
#endif
RETRO_API const char *retro_pt_build_id(void) { return "gpsp " PT_CORE_VERSION " src:" PT_SRC_ID; }

void retro_gpsp_twin_set_pad_hook(uint32_t (*hook)(uint32_t))
{
   gpsp_pad_hook = hook;
}

/* Twin state = the serialized machine (GBA_STATE_MEM_SIZE, BSON + zero
 * padding) followed by the cartridge save memory (SRAM / flash / EEPROM).
 * The save memory is not part of a gpSP savestate (the frontend owns it as
 * the .srm), but a game reads it while running: every copy of a GBA must
 * start from its owner's save memory, or the copies drift apart as soon as
 * the game reads its save (field case: "divergence: gba N frame 60"). */
#define PT_TWIN_BACKUP sizeof(gamepak_backup)

size_t retro_gpsp_twin_state_size(void)
{
   return GBA_STATE_MEM_SIZE + PT_TWIN_BACKUP;
}

size_t retro_gpsp_twin_machine_size(void)
{
   return GBA_STATE_MEM_SIZE;
}

bool retro_gpsp_twin_save(void *data, size_t size)
{
   if (!data || size != retro_gpsp_twin_state_size())
      return false;
   memset(data, 0, GBA_STATE_MEM_SIZE);
   twin_saving = 1;                 /* Wireless Adapter sessions add the adapter state */
   gba_save_state(data);
   twin_saving = 0;
   memcpy((u8 *)data + GBA_STATE_MEM_SIZE, gamepak_backup, PT_TWIN_BACKUP);
   return true;
}

bool retro_gpsp_twin_load(const void *data, size_t size)
{
   if (!data || size != retro_gpsp_twin_state_size())
      return false;
   if (!gba_load_state(data))
      return false;
   memcpy(gamepak_backup, (const u8 *)data + GBA_STATE_MEM_SIZE, PT_TWIN_BACKUP);
   /* How many samples a frame reads from the sound ring depends on this
    * fraction carried over from earlier frames (not in the state): every
    * copy of the GBA restarts it here, at the same emulated instant.
    * Reproduced divergence at 32768 Hz (the option's default) without it. */
   audio_samples_accumulator = 0.0f;
   return true;
}

/* Bytes of a twin state that carry information: the BSON document (not its
 * padding) and the save memory. */
size_t retro_gpsp_twin_state_used(const void *state, size_t *bson_len)
{
   u32 len = bson_read_u32((const u8 *)state);
   if (len > GBA_STATE_MEM_SIZE)
      len = GBA_STATE_MEM_SIZE;
   if (bson_len)
      *bson_len = len;
   return len;
}

/* Canonical hash of a twin state: the BSON document up to (not including)
 * its padding, then the save memory. No host pointers, no frontend data. */
uint64_t retro_gpsp_twin_hash_of(const void *state)
{
   const u8 *p = (const u8 *)state;
   uint64_t h = 0xcbf29ce484222325ULL;
   size_t len = retro_gpsp_twin_state_used(state, NULL), i;
   for (i = 0; i < len; i++) {
      h ^= p[i];
      h *= 0x100000001b3ULL;
   }
   for (i = 0; i < PT_TWIN_BACKUP; i++) {
      h ^= p[GBA_STATE_MEM_SIZE + i];
      h *= 0x100000001b3ULL;
   }
   return h;
}

static u8 *twin_hash_scratch;      /* freed in retro_deinit */

uint64_t retro_gpsp_twin_hash(void)
{
   const size_t n = retro_gpsp_twin_state_size();
   if (!twin_hash_scratch && !(twin_hash_scratch = (u8 *)malloc(n)))
      return 0;
   retro_gpsp_twin_save(twin_hash_scratch, n);
   return retro_gpsp_twin_hash_of(twin_hash_scratch);
}

/* One line describing a twin state: save memory type/size and hash. */
void retro_gpsp_twin_describe(const void *state, char *out, size_t len)
{
   const u8 *bak = (const u8 *)state + GBA_STATE_MEM_SIZE;
   const u8 *doc = bson_find_key((const u8 *)state, "backup");
   u32 type = 0, eeprom = 0, flash = 0;
   size_t used = 0, i;
   uint64_t h = 0xcbf29ce484222325ULL;
   static const char *const names[] = { "none", "sram", "flash", "eeprom", "unknown" };
   if (doc) {
      bson_read_int32(doc, "backup-type", &type);
      bson_read_int32(doc, "eeprom-size", &eeprom);
      bson_read_int32(doc, "flash-size", &flash);
   }
   for (i = 0; i < PT_TWIN_BACKUP; i++) {
      if (bak[i] != 0xFF)
         used = i + 1;
      h ^= bak[i];
      h *= 0x100000001b3ULL;
   }
   snprintf(out, len, "save memory: type=%s eeprom-size=%u flash-size=%u, %zu of %zu bytes not blank, fnv64=%016llx",
            type < 5 ? names[type] : "?", (unsigned)eeprom, (unsigned)flash, used,
            (size_t)PT_TWIN_BACKUP, (unsigned long long)h);
}

/* Link method this console asks for: "rfu" (Wireless Adapter) or "cable". */
const char *retro_gpsp_twin_link_method(void)
{
   return twin_rfu_method ? "rfu" : "cable";
}

uint32_t retro_gpsp_twin_frame(void)
{
   return frame_counter;
}

#ifdef GPSP_TWIN
#include "pt_sha256.h"

static void sha_hex(const void *data, size_t len, char *out)
{
   pt_sha256 s;
   uint8_t d[32];
   pt_sha256_init(&s);
   pt_sha256_update(&s, data, len);
   pt_sha256_final(&s, d);
   pt_hex(d, 32, out);
}

/* Identity of this GBA for the replica handshake. */
void retro_gpsp_twin_identity(char *bios, size_t blen, char *bios_avail, size_t alen,
                              char *drc, size_t dlen, char *engine, size_t elen)
{
   char hex[65];
   const char *dir = NULL;
   if (!memcmp(bios_rom, open_gba_bios_rom, sizeof(bios_rom)))
      snprintf(bios, blen, "builtin");
   else {
      sha_hex(bios_rom, sizeof(bios_rom), hex);
      snprintf(bios, blen, "%s", hex);
   }
   snprintf(bios_avail, alen, "none");
   if (environ_cb(RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY, &dir) && dir) {
      char p[MAX_PATH];
      snprintf(p, sizeof(p), "%s/gba_bios.bin", dir);
      RFILE *fd = filestream_open(p, RETRO_VFS_FILE_ACCESS_READ, RETRO_VFS_FILE_ACCESS_HINT_NONE);
      if (fd) {
         u8 *tmp = (u8 *)malloc(sizeof(bios_rom));
         if (tmp && filestream_read(fd, tmp, sizeof(bios_rom)) == sizeof(bios_rom) && tmp[0] == 0x18) {
            sha_hex(tmp, sizeof(bios_rom), hex);
            snprintf(bios_avail, alen, "%s", hex);
         }
         free(tmp);
         filestream_close(fd);
      }
   }
   snprintf(drc, dlen, "%s", dynarec_enable ? "enabled" : "disabled");
#if defined(HAVE_DYNAREC) && defined(__aarch64__)
   snprintf(engine, elen, "arm64");
#elif defined(HAVE_DYNAREC) && defined(__arm__)
   snprintf(engine, elen, "arm32");
#elif defined(HAVE_DYNAREC) && defined(__i386__)
   snprintf(engine, elen, "x86");
#elif defined(HAVE_DYNAREC) && defined(__mips__)
   snprintf(engine, elen, "mips");
#else
   snprintf(engine, elen, "none");
#endif
}

/* 1 when this GBA really runs on the recompiler (the JIT cache may be
 * unavailable, in which case the core silently uses the interpreter). */
void retro_gpsp_twin_jit_region(void *ptr, size_t size, void **used)
{
#if defined(MMAP_JIT_CACHE) && !defined(_WIN32)
   if (used)
      *used = map_jit_region_used();
   else
      map_jit_set_region(ptr, size);
#else
   if (used)
      *used = NULL;
#endif
}

int retro_gpsp_twin_engine(void)
{
   return dynarec_enable ? 1 : 0;
}

/* Value of an emulation option as this GBA actually runs it (not what the
 * frontend reports, not the declared default: e.g. an absent gpsp_sound_rate
 * runs at 65536 while its declared default is 32768). The other console's
 * copy of this GBA runs with exactly these values; reproduced divergence when
 * a copy fell back to its own frontend's value instead. */
const char *retro_gpsp_twin_option(const char *key)
{
   static char val[64];
   struct retro_variable v = { key, NULL };
   if (!strcmp(key, "gpsp_drc"))
      return dynarec_enable ? "enabled" : "disabled";
   if (!strcmp(key, "gpsp_bios"))
      return memcmp(bios_rom, open_gba_bios_rom, sizeof(bios_rom)) ? "official" : "builtin";
   if (!strcmp(key, "gpsp_sound_rate"))
      return sound_freq_bits == 15 ? "32768" : "65536";
   if (!strcmp(key, "gpsp_sprlim"))
      return sprite_limit ? "disabled" : "enabled";
   if (!strcmp(key, "gpsp_rtc"))
      return rtc_mode == FEAT_DISABLE ? "disabled" : rtc_mode == FEAT_ENABLE ? "enabled" : "auto";
   if (!strcmp(key, "gpsp_rumble"))
      return rumble_mode == FEAT_DISABLE ? "disabled" : rumble_mode == FEAT_ENABLE ? "enabled" : "auto";
   if (!strcmp(key, "gpsp_boot_mode"))
      return selected_boot_mode == boot_bios ? "bios" : "game";
   if (!strcmp(key, "gpsp_turbo_period")) {
      snprintf(val, sizeof(val), "%u", turbo_period);
      return val;
   }
   if (!environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &v) || !v.value)
      return NULL;
   snprintf(val, sizeof(val), "%s", v.value);
   return val;
}

#endif /* GPSP_TWIN */

/* Built on every platform: the phone link server (Android, no twin) needs it too.
 * Session-only changes for the visible GBA; (-1, -1) restores them.
 * Returns false when the change cannot be made safely right now (the CPU
 * is executing BIOS code), so the caller retries on the next frame. */
static u8 *saved_bios = NULL;
static void pt_free_saved_bios(void)
{
   free(saved_bios);
   saved_bios = NULL;
}
static int saved_dynarec = -1;
static int pt_rtc_saved = -1;      /* source to give back after the session, -1 = not pinned */
static int pt_rtc_option = -1;     /* option changed during the session */

bool retro_gpsp_twin_session_overrides(int builtin_bios, int interpreter)
{
   if (builtin_bios < 0 && interpreter < 0) {
      if (pt_rtc_saved >= 0) {
         rtc_set_time_source((rtc_time_source_type)(pt_rtc_option >= 0 ? pt_rtc_option : pt_rtc_saved));
         pt_rtc_saved = pt_rtc_option = -1;
      }
      if (saved_bios && reg[REG_PC] >= 0x4000) {
         memcpy(bios_rom, saved_bios, sizeof(bios_rom));
         free(saved_bios);
         saved_bios = NULL;
      }
      if (saved_dynarec >= 0) {
         dynarec_enable = saved_dynarec;
         saved_dynarec = -1;
#ifdef HAVE_DYNAREC
         flush_dynarec_caches();
#endif
      }
      return saved_bios == NULL;
   }
   if (builtin_bios > 0 && memcmp(bios_rom, open_gba_bios_rom, sizeof(bios_rom))) {
      if (reg[REG_PC] < 0x4000)
         return false;
      if (!saved_bios && !(saved_bios = (u8 *)malloc(sizeof(bios_rom))))
         return false;
      memcpy(saved_bios, bios_rom, sizeof(bios_rom));
      memcpy(bios_rom, open_gba_bios_rom, sizeof(bios_rom));
   }
   if (interpreter > 0 && dynarec_enable) {
      saved_dynarec = dynarec_enable;
      dynarec_enable = 0;
   }
   if (pt_rtc_saved < 0)
      pt_rtc_saved = (int)rtc_pin_deterministic();
   return true;
}

#ifdef GPSP_TWIN
void retro_pixeltether_status(char *buf, size_t len)
{
   if (phone_room_active()) {
      phone_room_stats(buf, len);
      return;
   }
   twin_host_stats(buf, len);
}

bool replica_core_frozen_frame(void)
{
   if (!replica_is_frozen())
      return false;
   /* Waiting for the other console: repeat the last frame, silence. */
   video_cb(NULL, GBA_SCREEN_WIDTH, GBA_SCREEN_HEIGHT, GBA_SCREEN_PITCH * 2);
   if (replica_waiting())
   {
      static int16_t silence[735 * 2];
      audio_batch_cb(silence, 735);
   }
   return true;
}
#endif

void retro_cheat_reset(void)
{
   if (pt_blocked("cheats"))
   {
      while (pt_cheat_n)
         free(pt_cheat_q[--pt_cheat_n].code);
      pt_cheat_clear = true;
      return;
   }
   cheat_clear();
}

void retro_cheat_set(unsigned index, bool enabled, const char* code)
{
   if (pt_blocked("cheats"))
   {
      if (pt_cheat_n < PT_CHEAT_QUEUE)
      {
         pt_cheat_q[pt_cheat_n].index  = index;
         pt_cheat_q[pt_cheat_n].on     = enabled;
         pt_cheat_q[pt_cheat_n++].code = strdup(code ? code : "");
      }
      return;
   }
   if (!enabled)
   {
      /* Per the libretro contract, retro_cheat_set with enabled=false
       * must deactivate the cheat at this index.  Without this, a user
       * toggling a cheat off in the frontend would have no effect:
       * the cheat would stay active until the next retro_cheat_reset()
       * or content load.  Note RetroArch typically calls
       * retro_cheat_reset followed by a full reapply on every change,
       * so the visible bug surface is small, but other frontends and
       * runtime API callers can hit this directly. */
      cheat_disable(index);
      return;
   }

   switch (cheat_parse(index, code))
   {
   case CheatErrorTooMany:
      show_warning_message("Too many active cheats!", 2500);
      break;
   case CheatErrorTooBig:
      show_warning_message("Cheats are too big!", 2500);
      break;
   case CheatErrorEncrypted:
      show_warning_message("Encrypted cheats are not supported!", 2500);
      break;
   case CheatErrorNotSupported:
      show_warning_message("Cheat type is not supported!", 2500);
      break;
   case CheatNoError:
      break;
   };
}

static void extract_directory(char* buf, const char* path, size_t size)
{
   char* base;

   strlcpy(buf, path, size);

   base = strrchr(buf, '/');

   if (base)
      *base = '\0';
   else
      strlcpy(buf, ".", size);
}

static void check_variables(bool started_from_load)
{
   struct retro_variable var;
   bool frameskip_type_prev;
   bool post_process_cc_prev;
   bool post_process_mix_prev;

#ifdef GPSP_TWIN
   if (!twin_is_shadow)
   {
      var.key   = "pixeltether_logs";
      var.value = NULL;
      replica_set_logs(environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value && !strcmp(var.value, "enabled"));
   }
#endif

#ifdef HAVE_DYNAREC
   var.key = "gpsp_drc";
   var.value = NULL;

   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
   {
      int prevvalue = dynarec_enable;
#ifdef GPSP_TWIN
      /* Never switch engines under a linked pair (it would diverge). */
      if (!started_from_load && pt_protected())
         ;
      else
#endif
      if (strcmp(var.value, "disabled") == 0)
         dynarec_enable = 0;
      else if (strcmp(var.value, "enabled") == 0)
         dynarec_enable = 1;

      /* Flush dynarec cache to ensure we do not execute old code */
      if (dynarec_enable != prevvalue)
         flush_dynarec_caches();
   }
   else
      dynarec_enable = 1;

#if defined(MMAP_JIT_CACHE)
   /* Without a translation cache the dynarec cannot run; pin the
    * interpreter regardless of the core option. */
   if (!rom_translation_cache)
      dynarec_enable = 0;
#endif
#else
   dynarec_enable = 0;
#endif

   var.key = "gpsp_rtc_time_source";
   var.value = NULL;
   {
      rtc_time_source_type source = RTC_TIME_SOURCE_DETERMINISTIC;

      if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value &&
          !strcmp(var.value, "system"))
         source = RTC_TIME_SOURCE_SYSTEM;

#ifdef GPSP_TWIN
      if (pt_rtc_saved >= 0)
         pt_rtc_option = (int)source;     /* linked: applied when the session ends */
      else
#endif
      rtc_set_time_source(source);
   }

   if (started_from_load) {
     var.key                = "gpsp_bios";
     var.value              = 0;
     if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
     {
        if (!strcmp(var.value, "auto"))
           selected_bios = auto_detect;
        else if (!strcmp(var.value, "builtin"))
           selected_bios = builtin_bios;
        else if (!strcmp(var.value, "official"))
           selected_bios = official_bios;
     }

     var.key                = "gpsp_boot_mode";
     var.value              = 0;
     if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
     {
        if (!strcmp(var.value, "game"))
           selected_boot_mode = boot_game;
        else if (!strcmp(var.value, "bios"))
           selected_boot_mode = boot_bios;
     }

     var.key                = "gpsp_rtc";
     var.value              = 0;
     if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
     {
        if (!strcmp(var.value, "disabled"))
           rtc_mode = FEAT_DISABLE;
        else if (!strcmp(var.value, "enabled"))
           rtc_mode = FEAT_ENABLE;
        else
           rtc_mode = FEAT_AUTODETECT;
     }

     var.key                = "gpsp_serial";
     var.value              = 0;
     if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
     {
        bool want_twin = !strcmp(var.value, "mul_twin") || !strcmp(var.value, "rfu_twin");
        twin_requested = want_twin;
        twin_rfu_method = !strcmp(var.value, "rfu_twin");
        {
           struct retro_variable cv = { "gpsp_link_connect", 0 };
           if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &cv) && cv.value)
              snprintf(link_connect_last, sizeof(link_connect_last), "%s", cv.value);
        }
        if (twin_rfu_method)
           serial_setting = SERIAL_MODE_RFU;   /* the game sees its adapter from boot */
        else if (want_twin)
           serial_setting = SERIAL_MODE_SERIAL_GENERIC;
        else if (!strcmp(var.value, "disabled"))
           serial_setting = SERIAL_MODE_DISABLED;
        else if (!strcmp(var.value, "rfu"))
           serial_setting = SERIAL_MODE_RFU;
        else if (!strcmp(var.value, "mul_poke"))
           serial_setting = SERIAL_MODE_SERIAL_POKE;
        else if (!strcmp(var.value, "mul_aw1"))
           serial_setting = SERIAL_MODE_SERIAL_AW1;
        else if (!strcmp(var.value, "mul_aw2"))
           serial_setting = SERIAL_MODE_SERIAL_AW2;
        else if (!strcmp(var.value, "mul_generic"))
           serial_setting = SERIAL_MODE_SERIAL_GENERIC;
        else if (!strcmp(var.value, "gbp"))
           serial_setting = SERIAL_MODE_GBP;
        else
           serial_setting = SERIAL_MODE_AUTO;
     }

     var.key                = "gpsp_rumble";
     var.value              = 0;
     if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
     {
        if (!strcmp(var.value, "disabled"))
           rumble_mode = FEAT_DISABLE;
        else if (!strcmp(var.value, "enabled"))
           rumble_mode = FEAT_ENABLE;
        else
           rumble_mode = FEAT_AUTODETECT;
     }
   }
#ifdef GPSP_TWIN
   else {
     /* Link Cable Mode can change while playing. The cable type stays as
      * chosen at load; only "Two local GBAs" is started or stopped here. */
     var.key   = "gpsp_serial";
     var.value = 0;
     if (!twin_is_shadow && environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
     {
        bool want_twin = !strcmp(var.value, "mul_twin") || !strcmp(var.value, "rfu_twin");
        /* The method is read when a session starts (HELLO "link="). */
        twin_rfu_method = !strcmp(var.value, "rfu_twin");
        if (twin_requested && !want_twin) {
           replica_stop("disabled by user");
           twin_host_close("disabled by user");
        }
        else if (want_twin && !twin_requested)
           replica_request_start();
        twin_requested = want_twin;
     }
     var.key   = "gpsp_link_connect";
     var.value = 0;
     if (!twin_is_shadow && environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value &&
         strcmp(var.value, link_connect_last))
     {
        struct retro_variable back = { "gpsp_link_connect", "ready" };
        snprintf(link_connect_last, sizeof(link_connect_last), "%s", var.value);
        replica_user_connect(twin_requested);
        /* put the "button" back; the echoed update then equals the stored value */
        if (strcmp(link_connect_last, "ready") && environ_cb(RETRO_ENVIRONMENT_SET_VARIABLE, &back))
           snprintf(link_connect_last, sizeof(link_connect_last), "ready");
     }
   }
#endif

   var.key                = "gpsp_sprlim";
   var.value              = 0;

   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value &&
       (started_from_load || !pt_protected()))
   {
      if (strcmp(var.value, "disabled") == 0)
         sprite_limit = 1;
      else if (strcmp(var.value, "enabled") == 0)
         sprite_limit = 0;
   }
   {
      static int sound_rate_configured = 0;
      struct retro_variable svar = { "gpsp_sound_rate", NULL };
      environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &svar);
      gpsp_apply_sound_rate(svar.value, sound_rate_configured ? environ_cb : NULL);
      sound_rate_configured = 1;
   }


   var.key                = "gpsp_frameskip";
   var.value              = 0;
   frameskip_type_prev    = current_frameskip_type;
   current_frameskip_type = no_frameskip;

   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
   {
      if (!strcmp(var.value, "auto"))
         current_frameskip_type = auto_frameskip;
      else if (!strcmp(var.value, "auto_threshold"))
         current_frameskip_type = auto_threshold_frameskip;
      else if (!strcmp(var.value, "fixed_interval"))
         current_frameskip_type = fixed_interval_frameskip;
   }

   var.key             = "gpsp_frameskip_threshold";
   var.value           = 0;
   frameskip_threshold = 33;

   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
      frameskip_threshold = strtol(var.value, NULL, 10);

   var.key   = "gpsp_frameskip_interval";
   var.value = 0;

   frameskip_interval = 0;

   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
      frameskip_interval = strtol(var.value, NULL, 10);

   /* (Re)Initialise frame skipping, if required */
   if (started_from_load ||
       (current_frameskip_type != frameskip_type_prev))
      init_frameskip();

   var.key              = "gpsp_color_correction";
   var.value            = NULL;
   post_process_cc_prev = post_process_cc;
   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
   {
      if (strcmp(var.value, "disabled") == 0)
         post_process_cc = false;
      else if (strcmp(var.value, "enabled") == 0)
         post_process_cc = true;
   }

   var.key               = "gpsp_frame_mixing";
   var.value             = NULL;
   post_process_mix_prev = post_process_mix;
   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
   {
      if (strcmp(var.value, "disabled") == 0)
         post_process_mix = false;
      else if (strcmp(var.value, "enabled") == 0)
         post_process_mix = true;
   }

   /* Check whether post processing options
    * have changed */
   if ((post_process_cc != post_process_cc_prev) ||
       (post_process_mix != post_process_mix_prev))
      init_post_processing();

   var.key           = "gpsp_turbo_period";
   var.value         = NULL;
   turbo_period      = TURBO_PERIOD_MIN;
   turbo_pulse_width = TURBO_PULSE_WIDTH_MIN;
   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
   {
      turbo_period = atoi(var.value);
      turbo_period = (turbo_period < TURBO_PERIOD_MIN) ?
            TURBO_PERIOD_MIN : turbo_period;
      turbo_period = (turbo_period > TURBO_PERIOD_MAX) ?
            TURBO_PERIOD_MAX : turbo_period;

      turbo_pulse_width = turbo_period >> 1;
      turbo_pulse_width = (turbo_pulse_width < TURBO_PULSE_WIDTH_MIN) ?
            TURBO_PULSE_WIDTH_MIN : turbo_pulse_width;
      turbo_pulse_width = (turbo_pulse_width > TURBO_PULSE_WIDTH_MAX) ?
            TURBO_PULSE_WIDTH_MAX : turbo_pulse_width;

      turbo_a_counter = 0;
      turbo_b_counter = 0;
   }
}

static void set_input_descriptors()
{
   struct retro_input_descriptor descriptors[] = {
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_LEFT,   "D-Pad Left" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_UP,     "D-Pad Up" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_DOWN,   "D-Pad Down" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_RIGHT,  "D-Pad Right" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_B,      "B" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_A,      "A" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_Y,      "Turbo B" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_X,      "Turbo A" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_SELECT, "Select" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_START,  "Start" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_L,      "L" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_R,      "R" },
      { 0 },
   };

   struct retro_input_descriptor descriptors_ff[] = {
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_LEFT,   "D-Pad Left" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_UP,     "D-Pad Up" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_DOWN,   "D-Pad Down" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_RIGHT,  "D-Pad Right" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_B,      "B" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_A,      "A" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_Y,      "Turbo B" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_X,      "Turbo A" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_SELECT, "Select" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_START,  "Start" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_L,      "L" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_R,      "R" },
      { 0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_L2,     "Fast Forward" },
      { 0 },
   };
#ifdef GPSP_TWIN
   {  /* R2 starts / cancels / ends the link (PixelTether); L2 is fast forward */
      struct retro_input_descriptor *src = descriptors_ff;
      struct retro_input_descriptor d[20];
      unsigned n = 0;
      while (src[n].description && n < 18) { d[n] = src[n]; n++; }
      d[n].port = 0; d[n].device = RETRO_DEVICE_JOYPAD; d[n].index = 0;
      d[n].id = RETRO_DEVICE_ID_JOYPAD_R2; d[n].description = "Link: start / cancel / end";
      n++;
      memset(&d[n], 0, sizeof(d[n]));
      environ_cb(RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS, d);
      return;
   }
#endif

   if (libretro_supports_ff_override)
      environ_cb(RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS, descriptors_ff);
   else
      environ_cb(RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS, descriptors);
}

static void set_memory_descriptors(void)
{
   const uint64_t mem = RETRO_MEMORY_SYSTEM_RAM;
   struct retro_memory_descriptor desc[2] = {
      { mem, iwram, 0x00000 + 0x8000, 0x3000000, 0, 0,  0x8000, NULL },
      { mem, ewram, 0x00000,          0x2000000, 0, 0, 0x40000, NULL },
   };
   struct retro_memory_map retromap = {
      desc,
      sizeof(desc) / sizeof(desc[0])
   };
   environ_cb(RETRO_ENVIRONMENT_SET_MEMORY_MAPS, &retromap);
}

bool retro_load_game(const struct retro_game_info* info)
{
   if (!info || !info->path)
      return false;

   /* If retro_init failed to allocate the frame buffer, refuse to load
    * rather than crash on the first video_run.  retro_init is allowed
    * to fail allocations silently; this is the point at which we have
    * to decide whether the core can usefully run. */
   if (!gba_screen_pixels)
      return false;

   /* init_gamepak_buffer() allocates the ROM buffers in 1MB blocks and
    * stops at the first failed malloc, so a memory-starved device can
    * leave none of them allocated.  load_gamepak() reads the cartridge
    * header straight out of gamepak_buffers[0], so there is no way to
    * proceed from here without dereferencing NULL. */
   if (!gamepak_buffer_count)
   {
      error_msg("Not enough memory to allocate the ROM buffer.");
      return false;
   }

   {
      struct retro_variable sv = { "gpsp_internal_shadow", NULL };
      twin_is_shadow = environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &sv) &&
                       sv.value && !strcmp(sv.value, "enabled");
   }
   twin_requested = false;
   check_variables(true);
   set_input_descriptors();

   char filename_bios[MAX_PATH];
   const char* dir = NULL;

   enum retro_pixel_format fmt = RETRO_PIXEL_FORMAT_RGB565;
   if (!environ_cb(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &fmt))
      info_msg("RGB565 is not supported.");

   extract_directory(main_path, info->path, sizeof(main_path));

   {  /* sort-saves-by-core under the distinct name: copy the game's .srm once from the stock-named folder */
      const char *sd = NULL;
      if (!strcmp(pt_core_name(), PT_OWN_NAME) &&
          environ_cb(RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY, &sd) && sd)
         pt_corename_save_continuity(sd, PT_OWN_NAME, GPSP_NAME, info->path, info_msg);
   }

   bool bios_loaded = false;
   if (selected_bios == auto_detect || selected_bios == official_bios)
   {
     /* Build '<dir>/gba_bios.bin'.  strlcpy returns the source length,
      * so we can reuse it as the offset for the suffix append - one
      * less strlen call than a strlcat-style pattern, and bounded
      * against MAX_PATH overflow either way.  If the directory path
      * was already truncated (len >= sizeof(filename_bios)), the
      * subsequent load_bios will fail and we fall back to the
      * built-in BIOS - the right outcome for a pathological frontend
      * path. */
     const char *base_dir = (environ_cb(RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY, &dir) && dir)
                            ? dir : main_path;
     size_t len = strlcpy(filename_bios, base_dir, sizeof(filename_bios));
     if (len < sizeof(filename_bios))
        strlcpy(filename_bios + len, "/gba_bios.bin", sizeof(filename_bios) - len);

     bios_loaded = true;

     if (load_bios(filename_bios) != 0)
     {
        if (selected_bios == official_bios)
          show_warning_message("Could not load BIOS image file, using built-in BIOS", 2500);
        bios_loaded = false;
     }

     if (bios_loaded && bios_rom[0] != 0x18)
     {
        if (selected_bios == official_bios)
          show_warning_message("BIOS image seems incorrect, using built-in BIOS", 2500);
        bios_loaded = false;
     }
   }

   if (!bios_loaded) {
     /* Load the built-in BIOS */
     memcpy(bios_rom, open_gba_bios_rom, sizeof(bios_rom));
   }

   memset(gamepak_backup, 0xff, sizeof(gamepak_backup));
   if (load_gamepak(info, info->path, rtc_mode, rumble_mode, serial_setting) != 0)
   {
      error_msg("Could not load the game file.");
      return false;
   }

   if (selected_bios != builtin_bios && gamepak_header_nonstandard)
   {
      show_warning_message("Non-standard ROM header detected, using built-in BIOS", 2500);
      memcpy(bios_rom, open_gba_bios_rom, sizeof(bios_rom));
   }

   extern bool require_m1_hle_bios;

   if (selected_bios != builtin_bios && require_m1_hle_bios)
   {
      show_warning_message("Pokemon ROM Hack (M1) detected, forcing built-in BIOS", 2500);
      memcpy(bios_rom, open_gba_bios_rom, sizeof(bios_rom));
   }

#ifdef HAVE_DYNAREC
   if (gamepak_mini_materialized && dynarec_enable)
   {
      dynarec_enable = 0;
      flush_dynarec_caches();
      show_warning_message("Mini ROM detected, dynamic recompiler disabled", 2500);
   }
#endif

   struct retro_rumble_interface rumbleif;
   if (environ_cb(RETRO_ENVIRONMENT_GET_RUMBLE_INTERFACE, &rumbleif))
      rumble_cb = rumbleif.set_rumble_state;
   else
      rumble_cb = NULL;

   reset_gba();

   set_memory_descriptors();

#ifdef GPSP_TWIN
   if (!twin_is_shadow) {
      replica_attach_content(info->path, environ_cb);
      phone_room_attach(info->path, environ_cb);
      if (twin_requested)
         replica_request_start();
   }
#endif

   return true;
}

bool retro_load_game_special(unsigned game_type,
                             const struct retro_game_info* info, size_t num_info)
{
   return false;
}

void retro_unload_game(void)
{
#ifdef GPSP_TWIN
   if (!twin_is_shadow) {
      phone_room_stop("content unloaded", false);
      replica_stop("content unloaded");
      twin_host_close(NULL);
      replica_detach_content();
      phone_room_detach();
      if (pt_prot_on)
         pt_protect_tick();
   }
#endif
   if (libretro_ff_enabled)
      set_fastforward_override(false);

   libretro_supports_bitmasks    = false;
   libretro_supports_ff_override = false;
   libretro_ff_enabled           = false;
   libretro_ff_enabled_prev      = false;

   turbo_period      = TURBO_PERIOD_MIN;
   turbo_pulse_width = TURBO_PULSE_WIDTH_MIN;
   turbo_a_counter   = 0;
   turbo_b_counter   = 0;
}

unsigned retro_get_region(void)
{
   return RETRO_REGION_NTSC;
}

void* retro_get_memory_data(unsigned id)
{
   if (id == RETRO_MEMORY_SAVE_RAM)
      return gamepak_backup;
   else if (id == RETRO_MEMORY_SYSTEM_RAM)
      return ewram;

   return NULL;
}

size_t retro_get_memory_size(unsigned id)
{
   if (id == RETRO_MEMORY_SAVE_RAM)
      return 0x20000;  /* Assume 128KiB, biggest possible save */
   else if (id == RETRO_MEMORY_SYSTEM_RAM)
      return 0x40000;

   return 0;
}

#ifdef GPSP_TWIN
int gpsp_frontend_button(unsigned id);
/* R2 = link toggle (one action per press, never game input; L2 is fast forward):
 *  idle               -> Link Cable Mode "Two local GBAs" (if it was not) and
 *                        Start Link Connection: the game pauses and waits;
 *  waiting            -> cancel the wait, the game resumes;
 *  preparing / linked -> end the session cleanly on both consoles
 *                        (END_REQ path), normal controls restored.
 * Turning the link off also gives Link Cable Mode back if R2 had set it. */
static bool pt_r2_prev;
static bool pt_r2_set_mode;
static char pt_r2_prev_serial[24];

static void pt_r2_mode(bool on)
{
   struct retro_variable v = { "gpsp_serial", NULL };
   if (on) {
      if (twin_requested)
         return;
      snprintf(pt_r2_prev_serial, sizeof(pt_r2_prev_serial), "%s",
               environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &v) && v.value ? v.value : "auto");
      twin_requested = true;          /* set first: the echoed update is then a no-op */
      pt_r2_set_mode = true;
      /* Wireless Adapter chosen: link with the adapter, else with the cable. */
      twin_rfu_method = !strcmp(pt_r2_prev_serial, "rfu") || !strcmp(pt_r2_prev_serial, "rfu_twin");
      v.value = twin_rfu_method ? "rfu_twin" : "mul_twin";
      environ_cb(RETRO_ENVIRONMENT_SET_VARIABLE, &v);
   } else if (pt_r2_set_mode) {
      twin_requested = false;
      pt_r2_set_mode = false;
      v.value = pt_r2_prev_serial;
      environ_cb(RETRO_ENVIRONMENT_SET_VARIABLE, &v);
   }
}

void pt_r2_press(void)
{
   if (phone_room_active() || (!replica_waiting() && !pt_replica_linked())) {
      if (phone_room_toggle())
         return;
   }
   if (replica_waiting() && !pt_replica_linked()) {
      replica_user_connect(true);     /* second press: cancel ("Link cancelled") */
      pt_r2_mode(false);
      replica_log_line("R2: wait cancelled");
   } else if (pt_replica_linked()) {
      replica_stop("ended with R2");  /* END_REQ / ACK / COMMIT on both consoles */
      twin_host_close("ended with R2");
      pt_r2_mode(false);
      replica_log_line("R2: session ended");
   } else {
      pt_r2_mode(true);
      replica_log_line("R2: start link connection (%d)", replica_user_connect(true));
   }
}

/* While a game is linked (phone room playing, or console to console), R2 must be HELD for PT_R2_HOLD frames to
 * leave: a tap only shows the hint. Field, RG353V: a single stray R2 ended a Four Swords room mid-game. */
#define PT_R2_HOLD 60
static unsigned pt_r2_held;
static bool pt_r2_armed;
extern bool phone_room_playing(void);
extern bool phone_room_spanish(void);

static void pt_r2_tick(void)
{
   bool r2;
   if (!input_poll_cb)
      return;
   input_poll_cb();
   r2 = gpsp_frontend_button(RETRO_DEVICE_ID_JOYPAD_R2) != 0;
   if (phone_room_playing() || (pt_replica_linked() && !replica_waiting())) {
      /* only a press that STARTS while linked counts: the R2 that started the link may still be held */
      if (r2 && !pt_r2_prev)
         pt_r2_held = 0, pt_r2_armed = true;
      if (r2 && pt_r2_armed) {
         pt_r2_held++;
         if (pt_r2_held == 1)
            show_warning_message(phone_room_spanish() ? "Manten R2 1 segundo para salir del enlace."
                                                      : "Hold R2 for 1 second to leave the link.", 1500);
         {
            static int hold = -1;           /* PIXELTETHER_R2_HOLD: frames (tests use 1); default PT_R2_HOLD */
            if (hold < 0) { const char *e = getenv("PIXELTETHER_R2_HOLD"); hold = e && atoi(e) > 0 ? atoi(e) : PT_R2_HOLD; }
            if (pt_r2_held == (unsigned)hold)
               pt_r2_press();
         }
      } else if (!r2) {
         pt_r2_held = 0;
         pt_r2_armed = false;
      }
   } else {
      pt_r2_armed = false;
      if (r2 && !pt_r2_prev && pt_r2_held == 0)
         pt_r2_press();
      if (!r2)
         pt_r2_held = 0;
   }
   pt_r2_prev = r2;
}
#endif

static void run_frame(void)
{
   bool updated = false;
   int av_enable = 3;
#ifdef GPSP_TWIN
   int phone_step = PHONE_STEP_NORMAL;
   if (!twin_is_shadow) {
      extern bool replica_core_frozen_frame(void);
      pt_r2_tick();
      pt_protect_tick();
      phone_step = phone_room_run_frame_begin();
      if (phone_step == PHONE_STEP_NORMAL && pt_prot_on)
         pt_protect_tick();
      if (phone_step == PHONE_STEP_PAUSED || phone_step == PHONE_STEP_STALL) {
         video_cb(NULL, GBA_SCREEN_WIDTH, GBA_SCREEN_HEIGHT, GBA_SCREEN_PITCH * 2);
         if (phone_step == PHONE_STEP_PAUSED && audio_batch_cb) {
            static int16_t silence[735 * 2];
            audio_batch_cb(silence, 735);
         }
         return;
      }
      if (phone_step == PHONE_STEP_NORMAL) {
         replica_frame_tick();      /* lets the session start/stop between frames */
         twin_host_frame_begin();
         if (replica_core_frozen_frame()) {
            /* waiting for the other console: the user must still be able to cancel */
            bool upd = false;
            if (replica_waiting() && environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE, &upd) && upd)
               check_variables(false);
            twin_host_frame_end();
            return;
         }
      }
   }
#endif
   struct timespec diag_t0, diag_c0;
   clock_gettime(CLOCK_MONOTONIC, &diag_t0);
   clock_gettime(CLOCK_THREAD_CPUTIME_ID, &diag_c0);
   suppress_video_output = pt_headless ||
      (environ_cb(RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE, &av_enable) && !(av_enable & 1));

   input_poll_cb();
   update_input();

   rumble_frame_reset();

   if (serial_mode == SERIAL_MODE_SERIAL_GENERIC)
      seriallink_frame_begin();

   /* Check whether current frame should
    * be skipped */
   skip_next_frame = 0;

   if (current_frameskip_type != no_frameskip)
   {
      switch (current_frameskip_type)
      {
         case auto_frameskip:

            skip_next_frame =
                  (audio_buff_active && audio_buff_underrun) ?
                        1 : 0;

            if (!skip_next_frame ||
                (frameskip_counter >= FRAMESKIP_MAX))
            {
               skip_next_frame   = 0;
               frameskip_counter = 0;
            }
            else
               frameskip_counter++;

            break;
         case auto_threshold_frameskip:

            skip_next_frame =
                  (audio_buff_active &&
                        (audio_buff_occupancy < frameskip_threshold)) ?
                              1 : 0;

            if (!skip_next_frame ||
                (frameskip_counter >= FRAMESKIP_MAX))
            {
               skip_next_frame   = 0;
               frameskip_counter = 0;
            }
            else
               frameskip_counter++;

            break;
         case fixed_interval_frameskip:

            if (frameskip_counter < frameskip_interval)
            {
               skip_next_frame   = 1;
               frameskip_counter++;
            }
            else
            {
               skip_next_frame   = 0;
               frameskip_counter = 0;
            }

            break;
         default:
            skip_next_frame = 0;
            break;
      }
   }

#ifdef GPSP_TWIN
   if (phone_step == PHONE_STEP_PLAY)
      skip_next_frame = 0;
#endif

#ifdef PT_BENCH
   if (pt_bench_video == 0)
      skip_next_frame = 1;
   else if (pt_bench_video == 2)
      skip_next_frame = (pt_bench_fc++ & 1);
#endif

   /* If frameskip settings have changed, update
    * frontend audio latency */
   if (update_audio_latency)
   {
      environ_cb(RETRO_ENVIRONMENT_SET_MINIMUM_AUDIO_LATENCY,
            &audio_latency);
      update_audio_latency = false;
   }

   /* This runs just a frame */
   #ifdef HAVE_DYNAREC
   if (dynarec_enable)
      execute_arm_translate(execute_cycles);
   else
   #endif
   {
      /* Sticky bits only used in interpreter */
      clear_gamepak_stickybits();
      execute_arm(execute_cycles);
   }

   if (rumble_cb) {
     // TODO: Add some user-option to select a rumble policy
     u32 strength = 0xffff * rumble_active_pct();
     rumble_cb(0, RETRO_RUMBLE_WEAK,   MIN(strength, 0xffff));
     rumble_cb(0, RETRO_RUMBLE_STRONG, MIN(strength, 0xffff) / 2);
   }

   audio_run();
   if (!suppress_video_output)
      video_run();

   switch (serial_mode) {
   case SERIAL_MODE_RFU:
     rfu_frame_update();
     break;
   case SERIAL_MODE_SERIAL_POKE:
     serialpoke_frame_update();
     break;
   };

#ifdef GPSP_TWIN
   if (!twin_is_shadow) {
      if (phone_step == PHONE_STEP_PLAY) {
         phone_room_run_frame_end();
         if (!phone_room_active() && pt_prot_on)
            pt_protect_tick();
      } else {
         twin_host_frame_end();
      }
   }
   if (!twin_is_shadow) {
      /* Multi-Play diagnostics: transfers per frame and frame time (serial.c), one line per 600 frames */
      struct timespec diag_t1;
      char diag[400];
      clock_gettime(CLOCK_MONOTONIC, &diag_t1);
      struct timespec diag_c1;
      clock_gettime(CLOCK_THREAD_CPUTIME_ID, &diag_c1);
      long long us = (long long)(diag_t1.tv_sec - diag_t0.tv_sec) * 1000000LL + (diag_t1.tv_nsec - diag_t0.tv_nsec) / 1000;
      long long cus = (long long)(diag_c1.tv_sec - diag_c0.tv_sec) * 1000000LL + (diag_c1.tv_nsec - diag_c0.tv_nsec) / 1000;
      if (serial_diag_frame(us < 0 ? 0u : us > 0xFFFFFFFFLL ? 0xFFFFFFFFu : (u32)us,
                            cus < 0 ? 0u : cus > 0xFFFFFFFFLL ? 0xFFFFFFFFu : (u32)cus, diag, sizeof(diag)))
         replica_log_line("%s (link mode %u, twin %s side %u, %s %u-bit, drc %s)", diag, (unsigned)serial_mode,
                          twin_active() ? "on" : "off", twin_active() ? twin_side() : 0u,
#if defined(__aarch64__)
                          "aarch64",
#elif defined(__arm__)
                          "arm",
#else
                          "other",
#endif
                          (unsigned)(sizeof(void *) * 8), dynarec_enable ? "on" : "off");
   }
#endif

   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE, &updated) && updated)
      check_variables(false);
}

/* L2 = fast forward where the frontend has none to ask for (muOS's Pickles): up to three more frames, unseen and unheard, before
 * the one that is shown, as many as fit in its time. Never with a link, starting or active. */
static void ff_no_video(const void *d, unsigned w, unsigned h, size_t p) { (void)d; (void)w; (void)h; (void)p; }
static size_t ff_no_audio(const int16_t *d, size_t n) { (void)d; return n; }

void retro_run(void)
{
   int n = 1;
   if (
#ifdef GPSP_TWIN
       !twin_is_shadow &&
#endif
       !libretro_supports_ff_override && !pt_protected() && input_l2_held())
   {
      const retro_video_refresh_t video = video_cb;
      const retro_audio_sample_batch_t audio = audio_batch_cb;
      struct timespec a, b;
      int i;
      clock_gettime(CLOCK_MONOTONIC, &a);
      for (i = 0; i < 3 && !pt_protected(); i++)
      {
         double ms;
         video_cb = ff_no_video;
         audio_batch_cb = ff_no_audio;
         run_frame();
         video_cb = video;
         audio_batch_cb = audio;
         clock_gettime(CLOCK_MONOTONIC, &b);
         ms = (b.tv_sec - a.tv_sec) * 1e3 + (b.tv_nsec - a.tv_nsec) / 1e6;
         if (ms * (i + 2) / (i + 1) > 15.0)
            break;
      }
   }
#ifdef GPSP_TWIN
   if (!twin_is_shadow)
#endif
   if (pt_protected() && !pt_waiting_only())
   {                               /* the linked game keeps its own speed */
      static double due;
      bool odd;
      n = pt_pace(&due, 16777216.0 / 280896.0, environ_cb, &odd);
      if (odd)
         pt_notice(PTN_UNAVAILABLE);
   }
   while (n-- > 0)
      run_frame();
}

unsigned retro_api_version(void)
{
   return RETRO_API_VERSION;
}
