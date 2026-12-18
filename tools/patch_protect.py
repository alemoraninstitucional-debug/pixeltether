"""gpSP: Cable Link Session Protection (docs/CABLE-LINK-PROTECTION.md).
Active while a replica session is being prepared/running, while the twin pair is
open, or while a conventional cable link (RetroArch netpacket) is up."""
p = '/root/gbl/v07/src/gpsp/libretro/libretro.c'
s = open(p).read()
def rep(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:60], s.count(old))
    s = s.replace(old, new)

# forward declarations near the top
rep('#include "replica_net.h"\n', '#include "replica_net.h"\n'
    '#include <time.h>\n'
    'bool pt_protected(void);\n'
    'void pt_notice(int kind);\n'
    'enum { PTN_ON, PTN_UNAVAILABLE, PTN_RESTORED };\n')

# gpSP's own fast-forward (turbo hotkey) must not bypass the protection
rep('   environ_cb(RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE, &ff_override);\n}',
    '   if (pt_protected())             /* Cable Link: no fast forward at all */\n'
    '   {\n'
    '      ff_override.fastforward    = false;\n'
    '      ff_override.inhibit_toggle = true;\n'
    '   }\n'
    '   environ_cb(RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE, &ff_override);\n}')

block = r'''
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

bool pt_protected(void)
{
#ifdef GPSP_TWIN
   if (twin_is_shadow)
      return false;
#endif
   return pt_replica_linked() || pt_conv_linked();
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
   struct retro_throttle_state ts;
   if (on != pt_prot_on)
   {
      pt_prot_on = on;
      pt_ff_inhibit(on);
      if (on)
      {
         pt_prot_replica = pt_replica_linked();
         pt_notice(PTN_ON);
      }
      else if (!pt_prot_replica)                /* the replica posts its own */
         pt_notice(PTN_RESTORED);
   }
   if (!on || !environ_cb)
      return;
   ts.mode = RETRO_THROTTLE_NONE;
   ts.rate = 0.0f;
   if (!environ_cb(RETRO_ENVIRONMENT_GET_THROTTLE_STATE, &ts))
      return;
   if (ts.mode == RETRO_THROTTLE_FAST_FORWARD || ts.mode == RETRO_THROTTLE_SLOW_MOTION ||
       ts.mode == RETRO_THROTTLE_FRAME_STEPPING || ts.mode == RETRO_THROTTLE_REWINDING)
   {
      pt_notice(PTN_UNAVAILABLE);
#ifdef GPSP_TWIN
      if (pt_replica_linked())
      {
         replica_stop("protection: frontend timing changed");
         twin_host_close("protection: frontend timing changed");
         return;
      }
#endif
      seriallink_reset();                       /* conventional link: unplug */
   }
}

void retro_set_controller_port_device'''
rep('\nvoid retro_set_controller_port_device', block)

# reset: ignored while linked (was: end the session)
rep('''#ifdef GPSP_TWIN
   /* Resetting one GBA of a linked pair cannot be mirrored safely. */
   if (!twin_is_shadow && twin_host_active()) {
      replica_stop("reset");
      twin_host_close("reset");
   }
#endif
   reset_gba();''', '''   if (pt_protected())
   {
      pt_notice(PTN_UNAVAILABLE);   /* a unilateral reset would desync the pair */
      return;
   }
   reset_gba();''')

# frontend serialization refused (internal snapshots use retro_gpsp_twin_save)
rep('''#ifdef GPSP_TWIN
   /* A state of one half of a linked pair is not a consistent snapshot. */
   if (twin_host_active())
      return false;
#endif''', '''   /* Frontend save state / rewind / run-ahead while linked: refused.
    * PixelTether's own snapshots use retro_gpsp_twin_save, not this. */
   if (pt_protected())
   {
      pt_notice(PTN_UNAVAILABLE);
      return false;
   }''')
rep('''#ifdef GPSP_TWIN
   /* Never restore one side unilaterally while the cable is live. */
   if (twin_host_active())
      return false;
#endif''', '''   if (pt_protected())
   {
      pt_notice(PTN_UNAVAILABLE);
      return false;
   }''')

# cheats
rep('void retro_cheat_reset(void)\n{\n', 'void retro_cheat_reset(void)\n{\n'
    '   if (pt_protected()) { pt_notice(PTN_UNAVAILABLE); return; }\n')
rep('void retro_cheat_set(unsigned index, bool enabled, const char* code)\n{\n',
    'void retro_cheat_set(unsigned index, bool enabled, const char* code)\n{\n'
    '   if (pt_protected()) { pt_notice(PTN_UNAVAILABLE); return; }\n')

# sprite limit frozen during a link (emulation-affecting)
rep('''   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value)
   {
      if (strcmp(var.value, "disabled") == 0)
         sprite_limit = 1;''', '''   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value &&
       (started_from_load || !pt_protected()))
   {
      if (strcmp(var.value, "disabled") == 0)
         sprite_limit = 1;''')
# drc guard: generalise twin_host_active() -> pt_protected()
rep('      if (!started_from_load && twin_host_active())\n         ;\n',
    '      if (!started_from_load && pt_protected())\n         ;\n')

# tick at the very start of the visible frame
rep('''   if (!twin_is_shadow) {
      extern bool replica_core_frozen_frame(void);
      replica_frame_tick();''', '''   if (!twin_is_shadow) {
      extern bool replica_core_frozen_frame(void);
      pt_protect_tick();
      replica_frame_tick();''')
open(p, 'w').write(s)
print('libretro.c patched')
