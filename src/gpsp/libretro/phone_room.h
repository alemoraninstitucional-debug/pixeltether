#ifndef PHONE_ROOM_H
#define PHONE_ROOM_H

#include <stdbool.h>
#include <stddef.h>
#include "libretro.h"
#include "twin_host.h"

enum phone_room_step {
  PHONE_STEP_NORMAL = 0,   /* phone room inactive: run normal frame */
  PHONE_STEP_PAUSED,       /* CONNECTING / UPLOADING / READY: duplicate frame + silence */
  PHONE_STEP_STALL,        /* PLAYING, waiting for transcript: duplicate frame */
  PHONE_STEP_PLAY,         /* PLAYING, transcript fed: run emulated frame, then call frame_end */
};

#ifdef GPSP_TWIN
void phone_room_attach(const char *rom_path, retro_environment_t env);
void phone_room_detach(void);
bool phone_room_active(void);
bool phone_room_waiting(void);
bool phone_room_toggle(void);
void phone_room_stop(const char *reason, bool notify);
int phone_room_run_frame_begin(void);
void phone_room_run_frame_end(void);
void phone_room_stats(char *buf, size_t len);
#endif

#endif
