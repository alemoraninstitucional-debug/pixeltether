#!/usr/bin/env python3
import re, sys
P = "/root/gbl/v07/src/gambatte/libgambatte/libretro/libretro.cpp"
s = open(P, encoding="utf-8").read()

def sub1(old, new, count=1):
    global s
    assert s.count(old) == count, (old, s.count(old))
    s = s.replace(old, new)

sub1("#include <cstdlib>\n", "#include <cstdlib>\n#include <ctime>\n")

block = r'''
/* ---- PixelTether notices + Cable Link Session Protection (contract 4/5) ---- */
enum PtMsg { PT_MSG_NOT_FOUND, PT_MSG_CONNECTED, PT_MSG_PROT_ON, PT_MSG_UNAVAILABLE,
             PT_MSG_RESTORED, PT_MSG_AUTH, PT_MSG_VERSION, PT_MSG_COUNT };

static unsigned long long pt_msg_last_ms[PT_MSG_COUNT];
static bool pt_msg_shown[PT_MSG_COUNT];

static unsigned long long pt_clock_ms(void)
{
   struct timespec ts;
   clock_gettime(CLOCK_MONOTONIC, &ts);
   return (unsigned long long)ts.tv_sec * 1000ULL + (unsigned long long)(ts.tv_nsec / 1000000);
}

/* RetroArch notice via SET_MESSAGE_EXT (SET_MESSAGE as fallback), in English or
 * Spanish (frontend language).  Protection/auth notices: at most one per kind
 * per 3 s.  Main thread only. */
static void pt_notify(PtMsg m)
{
   static const char *const en[PT_MSG_COUNT] = {
      "Connection not found.",
      "Cable Link connected.",
      "Cable Link protection enabled.",
      "This function is unavailable during Cable Link.",
      "Cable Link disconnected. Normal controls restored.",
      "Cable Link authentication failed.",
      "Cable Link version mismatch." };
   static const char *const es[PT_MSG_COUNT] = {
      "Conexi\xc3\xb3n no encontrada.",
      "Cable Link conectado.",
      "Protecci\xc3\xb3n Cable Link activada.",
      "Esta funci\xc3\xb3n no est\xc3\xa1 disponible durante Cable Link.",
      "Cable Link desconectado. Funciones normales restauradas.",
      "Fall\xc3\xb3 la autenticaci\xc3\xb3n de Cable Link.",
      "Versi\xc3\xb3n de Cable Link incompatible." };
   unsigned lang = RETRO_LANGUAGE_ENGLISH;
   struct retro_message_ext ext;
   const char *text;
   if (m >= PT_MSG_PROT_ON)
   {
      unsigned long long now = pt_clock_ms();
      if (pt_msg_shown[m] && now - pt_msg_last_ms[m] < 3000ULL)
         return;
      pt_msg_shown[m]   = true;
      pt_msg_last_ms[m] = now;
   }
   environ_cb(RETRO_ENVIRONMENT_GET_LANGUAGE, &lang);
   text = (lang == RETRO_LANGUAGE_SPANISH) ? es[m] : en[m];
   memset(&ext, 0, sizeof(ext));
   ext.msg      = text;
   ext.duration = 4000;
   ext.priority = 3;
   ext.level    = RETRO_LOG_INFO;
   ext.target   = RETRO_MESSAGE_TARGET_OSD;
   ext.type     = RETRO_MESSAGE_TYPE_NOTIFICATION;
   ext.progress = -1;
   if (!environ_cb(RETRO_ENVIRONMENT_SET_MESSAGE_EXT, &ext))
   {
      struct retro_message msg;
      msg.msg    = text;
      msg.frames = 240;
      environ_cb(RETRO_ENVIRONMENT_SET_MESSAGE, &msg);
   }
}

static void check_variables(bool startup);

#ifdef PT_DIRECTLINK
static bool pt_prot_active  = false; /* protection engaged for the current link */
static bool pt_opts_pending = false; /* option update deferred until the link ends */

static void pt_ff_override(bool inhibit)
{
   struct retro_fastforwarding_override o;
   memset(&o, 0, sizeof(o));
   o.ratio          = 1.0f;
   o.fastforward    = false;
   o.notification   = false;
   o.inhibit_toggle = inhibit;
   environ_cb(RETRO_ENVIRONMENT_SET_FASTFORWARDING_OVERRIDE, &o);
}

/* True (and a notice) when a frontend-driven function must be refused. */
static bool pt_refuse(void)
{
   if (!gb_pt_link.linked())
      return false;
   pt_notify(PT_MSG_UNAVAILABLE);
   return true;
}

static void pt_prot_begin(void)
{
   if (pt_prot_active)
      return;
   pt_prot_active  = true;
   pt_opts_pending = false;
   pt_ff_override(true);
   pt_notify(PT_MSG_PROT_ON);
}

static void pt_prot_end(bool notify)
{
   if (!pt_prot_active)
      return;
   pt_prot_active = false;
   pt_ff_override(false);
   if (notify)
      pt_notify(PT_MSG_RESTORED);
   if (pt_opts_pending)
   {
      pt_opts_pending = false;
      check_variables(false);
   }
}

static bool pt_link_mode_is_direct(void)
{
   struct retro_variable var = {0};
   var.key = "gambatte_gb_link_mode";
   return environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) && var.value &&
          !strcmp(var.value, "Direct Link Auto");
}

/* Slow motion, frame stepping, rewinding (or fast-forward the frontend did not
 * inhibit) would desync the two consoles: end the link safely. */
static void pt_throttle_check(void)
{
   struct retro_throttle_state ts;
   if (!gb_pt_link.linked())
      return;
   memset(&ts, 0, sizeof(ts));
   if (!environ_cb(RETRO_ENVIRONMENT_GET_THROTTLE_STATE, &ts))
      return;
   if (ts.mode == RETRO_THROTTLE_SLOW_MOTION || ts.mode == RETRO_THROTTLE_FRAME_STEPPING ||
       ts.mode == RETRO_THROTTLE_REWINDING || ts.mode == RETRO_THROTTLE_FAST_FORWARD)
   {
      gambatte_log(RETRO_LOG_INFO, "PixelTether link: throttle mode %u during Cable Link; ending link\n", ts.mode);
      gb_pt_link.endLink();
   }
}
#define PT_REFUSE() pt_refuse()
#else
#define PT_REFUSE() false
#endif
'''
anchor = "static bool gb_direct_prev = false; /* was Direct Link Auto selected at the previous options read */\n#endif\n"
sub1(anchor, anchor.replace("#endif\n", "") + block + "#endif\n")

# remove old notify block
m = re.search(r'#ifdef HAVE_NETWORK\nenum PtMsg \{ PT_MSG_NOT_FOUND.*?environ_cb\(RETRO_ENVIRONMENT_SET_MESSAGE, &msg\);\n\}\n#endif\n\n', s, re.S)
assert m
# the new block lives in the first #ifdef HAVE_NETWORK; old one is the second
second = [x for x in re.finditer(r'#ifdef HAVE_NETWORK\nenum PtMsg \{ PT_MSG_NOT_FOUND, PT_MSG_DISCONNECTED', s)]
assert len(second) == 1
m = re.search(r'#ifdef HAVE_NETWORK\nenum PtMsg \{ PT_MSG_NOT_FOUND, PT_MSG_DISCONNECTED.*?environ_cb\(RETRO_ENVIRONMENT_SET_MESSAGE, &msg\);\n\}\n#endif\n\n', s, re.S)
s = s[:m.start()] + s[m.end():]

sub1("void retro_reset()\n{\n", "void retro_reset()\n{\n   if (PT_REFUSE())\n      return; /* Cable Link session protection */\n")
sub1("bool retro_serialize(void *data, size_t size)\n{\n", "bool retro_serialize(void *data, size_t size)\n{\n   if (PT_REFUSE())\n      return false; /* Cable Link session protection */\n")
sub1("bool retro_unserialize(const void *data, size_t size)\n{\n", "bool retro_unserialize(const void *data, size_t size)\n{\n   if (PT_REFUSE())\n      return false; /* Cable Link session protection */\n")
sub1("void retro_cheat_reset()\n{\n", "void retro_cheat_reset()\n{\n   if (PT_REFUSE())\n      return;\n")
sub1("void retro_cheat_set(unsigned index, bool enabled, const char *code)\n{\n", "void retro_cheat_set(unsigned index, bool enabled, const char *code)\n{\n   if (PT_REFUSE())\n      return;\n")

sub1("   gb_pt_link.stop();\n   gb.setSerialIO(NULL);\n   gb_direct_prev = false;\n",
     "   gb_pt_link.stop();\n   gb.setSerialIO(NULL);\n   gb_direct_prev = false;\n   pt_prot_end(false);\n   pt_opts_pending = false;\n")

sub1("""   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE, &updated) && updated)
      check_variables(false);
}""", """   if (environ_cb(RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE, &updated) && updated)
   {
#ifdef PT_DIRECTLINK
      /* options that change emulation stay frozen while the cable is linked;
       * they are applied when the link ends (changing the link mode itself
       * is still honoured and ends the link) */
      if (gb_pt_link.linked() && pt_link_mode_is_direct())
         pt_opts_pending = true;
      else
#endif
         check_variables(false);
   }
}""")

i = s.index("#ifdef PT_DIRECTLINK\nstatic void pt_handle_event(PtLink::Event e)")
j = s.index("unsigned retro_api_version()")
new_tail = '''#ifdef PT_DIRECTLINK
static void pt_handle_event(PtLink::Event e)
{
   if (e == PtLink::EV_CONNECTED)
   {
      pt_notify(PT_MSG_CONNECTED);
      pt_prot_begin();
   }
   else if (e == PtLink::EV_FAILED)
      pt_notify(PT_MSG_NOT_FOUND);
   else if (e == PtLink::EV_AUTH_FAILED)
      pt_notify(PT_MSG_AUTH);
   else if (e == PtLink::EV_VERSION)
      pt_notify(PT_MSG_VERSION);
   else if (e == PtLink::EV_DROPPED)
   {
      gb.setSerialIO(NULL);
      pt_prot_end(true);
   }
}

/* The link may also end without an event (mode switched away in the options) */
static void pt_prot_sync(void)
{
   if (pt_prot_active && !gb_pt_link.linked())
      pt_prot_end(true);
}
#endif

void retro_run()
{
#ifdef PT_DIRECTLINK
   gb_pt_link.runBegin();
   pt_handle_event(gb_pt_link.poll());
   pt_throttle_check();
   pt_handle_event(gb_pt_link.poll());
#endif
   retro_run_core();
#ifdef PT_DIRECTLINK
   gb_pt_link.runEnd();
   pt_handle_event(gb_pt_link.poll());
   pt_prot_sync();
#endif
}

'''
s = s[:i] + new_tail + s[j:]
open(P, "w", encoding="utf-8").write(s)
print("patched")
