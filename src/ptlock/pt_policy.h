/* What a frontend may do with a game that is linked: play, and nothing else. Saving and loading states, resetting, cheats and every other
 * speed are for playing alone. Shared by the link cores (the same file in src/ptlock, src/gpsp/libretro and src/gambatte/libgambatte/libretro). */
#ifndef PT_POLICY_H
#define PT_POLICY_H
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "libretro.h"

/* muOS's Pickles turns save states off until the game is closed the first time a core refuses one. It gets this console's own game as it
 * was before the link instead of a refusal; other frontends are told no. */
static inline bool pt_refusal_sticks(void)
{
   static int v = -1;
   if (v < 0)
   {
      char exe[512];
      const char *e = getenv("PT_TEST_PICKLES");
      ssize_t n = readlink("/proc/self/exe", exe, sizeof(exe) - 1);
      exe[n > 0 ? n : 0] = 0;
      v = (e && *e == '1') || strstr(exe, "muxretro") || strstr(exe, "pickles");
   }
   return v != 0;
}

/* One linked frame is due every 1/fps s whatever speed the frontend asks for. Called once per retro_run: waits when it is fast forwarding,
 * returns how many frames to run now (more than one when it is in slow motion). *odd: another speed was asked for. */
static inline int pt_pace(double *due, double fps, retro_environment_t env, bool *odd)
{
   struct timespec ts;
   struct retro_throttle_state th;
   bool fast = false, slow = false;
   const double period = 1.0 / (fps > 20.0 && fps < 130.0 ? fps : 60.0);
   double now;
   int n = 1;
   memset(&th, 0, sizeof(th));
   if (env && env(RETRO_ENVIRONMENT_GET_THROTTLE_STATE, &th))
   {
      fast = th.mode == RETRO_THROTTLE_FAST_FORWARD;
      slow = th.mode == RETRO_THROTTLE_SLOW_MOTION;
   }
   else if (env && !env(RETRO_ENVIRONMENT_GET_FASTFORWARDING, &fast))
      fast = false;
   clock_gettime(CLOCK_MONOTONIC, &ts);
   now = ts.tv_sec + ts.tv_nsec / 1e9;
   *odd = fast || slow;
   if (*due < now - 0.25 || *due > now + 0.25)
      *due = now;
   if (fast && *due > now)
   {
      const double w = *due - now;
      ts.tv_sec = 0;
      ts.tv_nsec = (long)(w * 1e9);
      nanosleep(&ts, NULL);
      now = *due;
   }
   if (slow)
   {
      while (n < 4 && *due + n * period <= now)
         n++;
      *due += n * period;
   }
   else
      *due = (fast ? *due : now) + period;
   return n;
}
#endif
