#!/usr/bin/env python3
import re
P = "/root/gbl/v07/src/gambatte/libgambatte/libretro/libretro.cpp"
s = open(P, encoding="utf-8").read()
def sub(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old, s.count(old))
    s = s.replace(old, new)

# remove FF override helper + uses
i = s.index("static void pt_ff_override(bool inhibit)")
j = s.index("/* True (and a notice) when a frontend-driven function must be refused. */")
s = s[:i] + s[j:]
sub("   pt_ff_override(true);\n", "")
sub("   pt_ff_override(false);\n", "")
# refuse -> end link
i = s.index("/* True (and a notice) when a frontend-driven function must be refused. */")
j = s.index("static void pt_prot_begin(void)")
s = s[:i] + '''static void pt_handle_event(PtLink::Event e);

/* A game-altering frontend function (save/load state, cheats, reset) was
 * called while the cable is linked: end the link cleanly (the peer sees EOF,
 * the restored-controls notice is shown), then let the function run normally. */
static void pt_end_link_for_call(void)
{
   if (!gb_pt_link.linked())
      return;
   gambatte_log(RETRO_LOG_INFO, "PixelTether link: frontend function called during Cable Link; ending link\\n");
   gb_pt_link.endLink();
   pt_handle_event(gb_pt_link.poll());
}

''' + s[j:]
sub("#define PT_REFUSE() pt_refuse()", "#define PT_END_LINK() pt_end_link_for_call()")
sub("#ifndef PT_REFUSE\n#define PT_REFUSE() false\n#endif", "#ifndef PT_END_LINK\n#define PT_END_LINK() ((void)0)\n#endif")
s, n = re.subn(r"   if \(PT_REFUSE\(\)\)\n      return[^\n]*\n", "   PT_END_LINK(); /* Cable Link: ends the link, then runs normally */\n", s)
assert n == 5, n
open(P, "w", encoding="utf-8").write(s)
