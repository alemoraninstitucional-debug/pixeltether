#ifndef REPLICA_NET_H
#define REPLICA_NET_H

#include "libretro.h"
#include "twin_host.h"

#ifdef GPSP_TWIN
void replica_set_logs(bool on);
void replica_attach_content(const char *path, retro_environment_t env);
void replica_detach_content(void);
void replica_request_start(void);
void replica_stop(const char *reason);
int replica_user_connect(bool mode_is_twin);
bool replica_waiting(void);
void replica_frame_tick(void);
bool replica_is_frozen(void);
bool replica_session_protected(void);
unsigned replica_bad_frames(void);
const char *replica_shadow_option(const char *key);
void replica_log_line(const char *fmt, ...);
bool replica_dump_dir(char *out, size_t len);
bool replica_read_link_phone(char *peer_ip, size_t ip_len, int *server_port,
                             char *sid_hex, size_t sid_len,
                             char *key_hex, size_t key_len,
                             char *peer_kind, size_t kind_len,
                             char *name, size_t name_len);
#endif

#endif
