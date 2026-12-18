/* PixelTether Native Game (PTNG) Android module ABI.
 *
 * Contract between PixelTether Room (NativeGameActivity, subclassing SDLActivity + AuroraSurface) and dynamically
 * loaded native game modules stored in app-private storage (`files/native/<id>/lib<id>.so`, e.g. `libmelee.so`).
 *
 * SDL3 + Aurora host model (Melee):
 *   - The module links SDL 3.4.10 statically and exports SDL's JNI entry points, `SDL_main`, and
 *     `dev.encounter.aurora.AuroraSurface.nativeSetSurfaceReady`.
 *   - NativeGameActivity loads the module via a single `System.load()` path in `SDLActivity.loadLibraries()`,
 *     sets environment variables (`MELEE_DISC`, `MELEE_DATA_DIR`, `MELEE_CACHE_DIR`, `PT_MELEE_*`, and in room
 *     mode `MELEE_ONLINE_ROLE=room`, `PT_MELEE_ROOM`, `PT_MELEE_ROOM_SID`, `PT_MELEE_ROOM_KEY`), and provides
 *     `AuroraSurface` via `createSDLSurface()`.
 *   - Physical controllers reach the game natively through SDL3's Android controller manager; the on-screen
 *     GameCube pad is injected into SDL3 as a virtual gamepad via SDLControllerManager.
 *   - `ptng_set_local_pad` below remains the direct 8-byte pad ABI contract for modules that choose to export it.
 */
#ifndef PTNG_ANDROID_H
#define PTNG_ANDROID_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PTNG_ANDROID_ABI_VERSION 1
#define PTNG_MELEE_PAD_BYTES     8
#define PTNG_MAX_PAD_BYTES       16

/* GameCube / Melee 8-byte pad layout (matches native/netplay_session.h Pad bit positions):
 *   pad[0..1] : u16 buttons (little-endian: pad[0] = buttons & 0xFF, pad[1] = buttons >> 8)
 *   pad[2]    : main stick X  (s8, centre 0; -128 = left, 127 = right)
 *   pad[3]    : main stick Y  (s8, centre 0; -128 = down, 127 = up)
 *   pad[4]    : C-stick X     (s8, centre 0; -128 = left, 127 = right)
 *   pad[5]    : C-stick Y     (s8, centre 0; -128 = down, 127 = up)
 *   (the Melee room transport's wire format: native/netplay_room.cpp encode_room_pad)
 *   pad[6]    : L trigger     (0..255)
 *   pad[7]    : R trigger     (0..255) */
#define PTNG_GC_LEFT   (1u << 0)
#define PTNG_GC_RIGHT  (1u << 1)
#define PTNG_GC_DOWN   (1u << 2)
#define PTNG_GC_UP     (1u << 3)
#define PTNG_GC_Z      (1u << 4)
#define PTNG_GC_R      (1u << 5)
#define PTNG_GC_L      (1u << 6)
#define PTNG_GC_A      (1u << 8)
#define PTNG_GC_B      (1u << 9)
#define PTNG_GC_X      (1u << 10)
#define PTNG_GC_Y      (1u << 11)
#define PTNG_GC_START  (1u << 12)

static inline uint16_t ptng_gc_buttons(const uint8_t pad[8])
{
  return (uint16_t)((uint16_t)pad[0] | ((uint16_t)pad[1] << 8));
}

/* Single key=value environment entry passed to ptng_game_main (also applied via setenv before entry). */
struct ptng_env_pair {
  const char *key;
  const char *value;
};

/* Room join metadata delivered when running inside a PixelTether Game room (in_room == 1).
 * Session keys stay inside the local @pixeltether-link unix socket named by link_socket. */
struct ptng_room_info {
  int in_room;              /* 0 = solo (offline), 1 = Game room multiplayer */
  int local_host;           /* 1 = playing in this phone's own room (127.0.0.1 via pth_host_local_key) */
  const char *host;         /* room host IP ("127.0.0.1" for local host, or joined host IP) */
  int port;                 /* room TCP/UDP port (default 47775) */
  const char *room_name;    /* display name of the room */
  const char *player_name;  /* this phone's player name */
  const char *link_socket;  /* "@pixeltether-link" or fallback filesystem socket path */
};

/* Required module entry points */
typedef int (*ptng_game_main_fn)(int argc, const char *const *argv,
                                 const struct ptng_env_pair *env, int env_count);
typedef void (*ptng_set_local_pad_fn)(const uint8_t pad[8]);

/* Optional module hooks (resolved via dlsym; NULL-safe) */
typedef void (*ptng_set_surface_fn)(void *native_window, int width, int height);
typedef void (*ptng_set_room_info_fn)(const struct ptng_room_info *info);
typedef void (*ptng_set_paused_fn)(int paused);
typedef void (*ptng_request_stop_fn)(void);
typedef int (*ptng_get_renderer_info_fn)(char *out, size_t cap);
typedef double (*ptng_get_fps_fn)(void);

#ifdef __cplusplus
}
#endif

#endif /* PTNG_ANDROID_H */
