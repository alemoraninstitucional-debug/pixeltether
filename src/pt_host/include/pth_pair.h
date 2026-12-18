/* PTC7 pairing state machine (same wire as the consoles' net_pair.py). */
#ifndef PTH_PAIR_H
#define PTH_PAIR_H
#include <stddef.h>
#include <stdint.h>
#include "pth_crypto.h"

#define PTH_PAIR_DGRAM 1200
enum { PTH_PAIR_WAITING = 0, PTH_PAIR_PENDING, PTH_PAIR_CONFIRMED, PTH_PAIR_REJECTED, PTH_PAIR_FAILED };
enum { PTH_ERR_NONE = 0, PTH_ERR_VERSION, PTH_ERR_REJECTED };

struct pth_pair {
  int state, error, auto_confirm;
  int local_ok, peer_ok, have_key;
  uint8_t x[32], pub[PTH_DH_LEN];
  char nonce[17], name[25];
  char peer_nonce[17], peer_name[25];
  char local_kind[16], peer_kind[16];
  uint8_t peer_pub[PTH_DH_LEN];
  char sid[17];                 /* session id, 16 hex */
  uint8_t key[32];              /* session key */
  char code[5];                 /* 4-digit code (shown, not secret) */
  size_t lens[2];               /* lengths of the datagrams pth_pair_tick produced */
};

int pth_pair_init(struct pth_pair *p, const char *name, int auto_confirm);
void pth_pair_set_kind(struct pth_pair *p, const char *kind);
/* Datagrams to (re)send about every 0.5 s: returns how many, lengths in p->lens[]. */
size_t pth_pair_tick(struct pth_pair *p, uint8_t out[2][PTH_PAIR_DGRAM]);
/* One datagram from the peer; returns the length of a reply written to out (0 = none). */
size_t pth_pair_on_message(struct pth_pair *p, const uint8_t *d, size_t n, uint8_t out[PTH_PAIR_DGRAM]);
int pth_pair_confirm(struct pth_pair *p);
size_t pth_pair_reject(struct pth_pair *p, uint8_t out[PTH_PAIR_DGRAM]);
int pth_json_str(const char *js, size_t n, const char *key, char *out, size_t outlen);

#endif
