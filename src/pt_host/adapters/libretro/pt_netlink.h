/* Console-side link agent for the phone ("Join a room"): what linkd does for a console that joined a Wi-Fi room,
 * portable C (Android and PC tests).
 *   - PTC7 pairing over UDP 47771 with the console on the other side (pth_pair: same wire as net_pair.py),
 *   - the PT1 echo / probe heartbeat and the PTD1 diagnostic echo that linkd's net_echo.py does (without them the
 *     console reports "peer lost" after 10 s),
 *   - link.sock: the same one-JSON-object-per-connection service as backend/linksock.py + linkd.link_info(), on
 *     <dir>/link.sock and on the abstract name "@pixeltether-link". The cores in the frontend read it with
 *     pt_linkinfo.h (pt_li_get) exactly as on a console.
 * Address plan, contract.py: host 192.168.77.1, guest 192.168.77.2. The agent does not configure addresses: the
 * caller (Kotlin: the network the phone joined) passes the ones in use. */
#ifndef PT_NETLINK_H
#define PT_NETLINK_H
#include <stddef.h>

struct pt_nl;

struct pt_nl_cfg {
  const char *local_ip;       /* this phone on the room network */
  const char *peer_ip;        /* the console */
  const char *role;           /* "guest" (joined a console room) or "host" */
  const char *name;           /* name shown to the other side while pairing (1..24 chars) or NULL */
  const char *transport;      /* link.sock "transport" (consoles say "wifi-direct" for rooms); NULL = that */
  int port;                   /* UDP echo / pairing port, 0 = 47771 (tests move it) */
  const char *sock_dir;       /* directory of link.sock (created, 0700); NULL = none */
  int abstract;               /* also serve the abstract name @pixeltether-link */
  int auto_confirm;           /* confirm the pairing by itself (tests only: the app asks the user) */
  void (*log)(const char *line);
};

/* NULL + err on failure (no listener could be created, the address cannot be bound...) */
struct pt_nl *pt_nl_open(const struct pt_nl_cfg *c, char *err, size_t errlen);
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

/* WPA2 passphrase of a console room (backend/net_wfd.py psk_for): 16 lowercase hex chars into out[17]. 0 = ok */
int pt_nl_psk(const char *ssid, char out[17]);

#endif
