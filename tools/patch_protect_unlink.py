"""gpSP protection v2 (user decision 2026-12-03): during a replicated Cable Link session, any
frontend function that alters the game (save/load state, fast forward, rewind, slow motion,
frame advance, cheats, reset) ENDS the link on both consoles - exactly like opening the quick
menu - and then runs normally in single-player mode. A conventional cable (RetroArch netpacket)
cannot be closed by the core, so there the functions stay refused / inhibited."""
p = '/root/gbl/v07/src/gpsp/libretro/libretro.c'
s = open(p).read()
if 'pt_unlink_for' in s:
    print('already'); raise SystemExit
def rep(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:70], s.count(old))
    s = s.replace(old, new)

# forward declaration for the uses above the protection block
rep('void pt_notice(int kind);\n', 'void pt_notice(int kind);\nbool pt_unlink_for(const char *what);\n')

# gpSP's own turbo: replica link ends, conventional link keeps fast forward off
rep('''   if (pt_protected())             /* Cable Link: no fast forward at all */
   {
      ff_override.fastforward    = false;
      ff_override.inhibit_toggle = true;
   }''', '''   if (pt_protected() && ff_override.fastforward && !pt_unlink_for("fast forward"))
   {                               /* conventional cable: no fast forward at all */
      ff_override.fastforward    = false;
      ff_override.inhibit_toggle = true;
   }''')

rep('''bool pt_protected(void)
{''', '''/* A game-altering frontend function was used while linked. Replicated link: end it safely
 * on both consoles (END_REQ/ACK/COMMIT, same path as the quick menu) and let the function
 * run; returns true. Conventional cable: cannot be closed here; returns false (refuse). */
bool pt_unlink_for(const char *what)
{
#ifdef GPSP_TWIN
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
{''')

# fast-forward toggle is inhibited only for the conventional cable
rep('''      pt_prot_on = on;
      pt_ff_inhibit(on);''', '''      pt_prot_on = on;
      pt_ff_inhibit(on && !pt_replica_linked());''')
rep('''      pt_notice(PTN_UNAVAILABLE);
#ifdef GPSP_TWIN
      if (pt_replica_linked())
      {
         replica_stop("protection: frontend timing changed");
         twin_host_close("protection: frontend timing changed");
         return;
      }
#endif
      seriallink_reset();                       /* conventional link: unplug */''',
'''      if (!pt_unlink_for(ts.mode == RETRO_THROTTLE_FAST_FORWARD ? "fast forward" :
                         ts.mode == RETRO_THROTTLE_REWINDING ? "rewind" :
                         ts.mode == RETRO_THROTTLE_SLOW_MOTION ? "slow motion" : "frame advance"))
         seriallink_reset();                    /* conventional link: unplug */''')

# reset
rep('''   if (pt_protected())
   {
      pt_notice(PTN_UNAVAILABLE);   /* a unilateral reset would desync the pair */
      return;
   }
   reset_gba();''', '''   if (pt_protected() && !pt_unlink_for("reset"))
      return;                       /* conventional cable: a reset would desync it */
   reset_gba();''')
# save / load state (the link ends first, then the state is taken / restored normally)
rep('''   if (pt_protected())
   {
      pt_notice(PTN_UNAVAILABLE);
      return false;
   }''', '''   if (pt_protected() && !pt_unlink_for("state"))
      return false;''', 2)
# cheats
rep('   if (pt_protected()) { pt_notice(PTN_UNAVAILABLE); return; }\n',
    '   if (pt_protected() && !pt_unlink_for("cheats")) return;\n', 2)
open(p, 'w').write(s)
print('libretro.c: unlink-on-use applied')
