/* Console-side link agent for the phone ("Host a console room"): what linkd does for a console on a Wi-Fi room,
 * portable C (Android and PC tests).
 *   - PTC7 pairing over UDP 47771 with the console on the other side (pth_pair: same wire as net_pair.py, advertising
 *     "pk":"console" so a console joining the phone's DIRECT-PT-* Wi-Fi Direct group treats it as a console link),
 *   - the PT1 echo / probe heartbeat and the PTD1 diagnostic echo that linkd's net_echo.py does (without them the
 *     console reports "peer lost" after 10 s),
 *   - link.sock: the same one-JSON-object-per-connection service as backend/linksock.py + linkd.link_info(), on
 *     <dir>/link.sock and on the abstract name "@pixeltether-link". The cores in the frontend read it with
 *     pt_linkinfo.h (pt_li_get) exactly as on a console.
 * Address plan, contract.py: phone Wi-Fi Direct group owner 192.168.49.1, console guest 192.168.49.100..249/24
 * (peer_ip NULL or "" on role="host" waits for and latches the joining console's address on the same /24). */
#ifndef PT_NETLINK_H
#define PT_NETLINK_H
#include <stddef.h>
#include <stdint.h>

struct pt_nl;

struct pt_nl_cfg {
  const char *local_ip;       /* this phone on the room network (e.g. 192.168.49.1) */
  const char *peer_ip;        /* the console, or NULL/"" on role="host" to latch the first console on the same /24 */
  const char *role;           /* "host" (phone console room) or "guest" */
  const char *name;           /* name shown to the other side while pairing (1..24 chars) or NULL */
  const char *transport;      /* link.sock "transport" (consoles say "wifi-direct" for rooms); NULL = that */
  int port;                   /* UDP echo / pairing port, 0 = 47771 (tests move it) */
  const char *sock_dir;       /* directory of link.sock (created, 0700); NULL = none */
  int abstract;               /* also serve the abstract name @pixeltether-link */
  int auto_confirm;           /* confirm the pairing by itself (tests only: the app asks the user) */
  void (*log)(const char *line);
  /* link.sock "peer_kind" for the cores until pairing: NULL = "console". A guest then takes it from the pairing
   * ("android_host" for a phone's game room, so the in-app gpSP joins that room with R2 like a console does). */
  const char *peer_kind;
};

/* NULL + err on failure (no listener could be created, the address cannot be bound...) */
struct pt_nl *pt_nl_open(const struct pt_nl_cfg *c, char *err, size_t errlen);

/* Static link-info server (no UDP sockets, no PTC7 pairing or PT1 probes): serves a pre-established
 * in-process session on @pixeltether-link (and optional <sock_dir>/link.sock) so the phone's own
 * lockstep cores can join the phone's own room over 127.0.0.1 using the same path as console links. */
struct pt_nl_static_cfg {
  const char *peer_ip;        /* e.g. "127.0.0.1" */
  int server_port;            /* room TCP port (0 = 47775) */
  const char *role;           /* NULL = "guest" */
  const char *peer_kind;      /* NULL = "android_host" */
  const char *peer_name;      /* room name (optional) */
  const char *local_name;     /* phone player name reported to cores (optional) */
  const uint8_t *sid;         /* 8-byte session id */
  const uint8_t *key;         /* 32-byte session key */
  const char *sock_dir;       /* directory of fallback link.sock (optional) */
  int abstract;               /* serve @pixeltether-link */
  void (*log)(const char *line);
};
struct pt_nl *pt_nl_open_static(const struct pt_nl_static_cfg *c, char *err, size_t errlen);
void pt_nl_close(struct pt_nl *n);

/* the user pressed Confirm / Reject on the 4-digit code; 0 = done */
int pt_nl_confirm(struct pt_nl *n);
int pt_nl_reject(struct pt_nl *n);

/* UI document (never contains the key):
 * {"state":"connecting|pairing|connected|error","message":"msg.*","code":"1234"|null,"local_confirmed":bool,
 *  "peer_confirmed":bool,"peer_name":str|null,"rtt_ms":num|null,"paired":bool,"role":..,"local_ip":..,"peer_ip":..} */
size_t pt_nl_status(struct pt_nl *n, char *out, size_t cap);

/* the link.sock reply (what linkd.link_info() builds; session_id / session_key only while connected) */
size_t pt_nl_link_info(struct pt_nl *n, char *out, size_t cap);

/* 1 when the abstract unix socket @pixeltether-link is listening */
int pt_nl_has_abstract(struct pt_nl *n);
/* number of link.sock / @pixeltether-link queries answered */
unsigned pt_nl_served(struct pt_nl *n);

/* WPA2 passphrase of a console room (backend/net_wfd.py psk_for): 16 lowercase hex chars into out[17]. 0 = ok */
int pt_nl_psk(const char *ssid, char out[17]);

#endif
