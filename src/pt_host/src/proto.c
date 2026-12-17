/* PTH1 framing (see pth_proto.h). */
#include <string.h>
#include "pth_crypto.h"
#include "pth_proto.h"

void pth_chan_init(struct pth_chan *c, const uint8_t key[32], int host_side)
{
  memset(c, 0, sizeof(*c));
  memcpy(c->key, key, 32);
  c->host_side = host_side;
  c->tx_dir = host_side ? 'H' : 'C';
  c->rx_dir = host_side ? 'C' : 'H';
}

static void put32(uint8_t *p, uint32_t v) { p[0] = v >> 24; p[1] = v >> 16; p[2] = v >> 8; p[3] = v; }
static uint32_t get32(const uint8_t *p) { return (uint32_t)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }

size_t pth_seal(struct pth_chan *c, uint8_t type, const void *body, size_t blen, uint8_t *out, size_t cap)
{
  if (blen > PTH_MAX_BODY || cap < blen + PTH_OVERHEAD) return 0;
  /* direction rule: the host can only send host -> console types; a console only console -> host types */
  if (c->host_side ? type < 0x80 : type >= 0x80) return 0;
  const uint32_t len = (uint32_t)(12 + blen + 16);
  put32(out, len);
  out[4] = type; out[5] = 0; out[6] = 0; out[7] = 0;
  for (int i = 0; i < 8; i++) out[8 + i] = (uint8_t)(c->tx_seq >> (56 - 8 * i));
  if (blen) memmove(out + 16, body, blen);
  uint8_t tag[32];
  pth_hmac_sha256_3(c->key, 32, &c->tx_dir, 1, out, 16 + blen, NULL, 0, tag);
  memcpy(out + 16 + blen, tag, 16);
  c->tx_seq++;
  return 16 + blen + 16;
}

int pth_open(struct pth_chan *c, const uint8_t *buf, size_t avail, size_t *used, uint8_t *type,
             const uint8_t **body, size_t *blen)
{
  if (avail < 4) return 0;
  const uint32_t len = get32(buf);
  if (len < 28 || len > PTH_MAX_BODY + 28) return -1;
  if (avail < 4 + (size_t)len) return 0;
  uint64_t seq = 0;
  for (int i = 0; i < 8; i++) seq = seq << 8 | buf[8 + i];
  uint8_t tag[32];
  const size_t bl = len - 28;
  pth_hmac_sha256_3(c->key, 32, &c->rx_dir, 1, buf, 16 + bl, NULL, 0, tag);
  if (!pth_ct_equal(tag, buf + 16 + bl, 16)) return -1;
  if (seq != c->rx_seq) return -1;
  const uint8_t t = buf[4];
  if (c->host_side ? t >= 0x80 : t < 0x80) return -1;
  c->rx_seq++;
  *type = t;
  *body = buf + 16;
  *blen = bl;
  *used = 4 + len;
  return 1;
}

static void wput(struct pth_w *w, const void *d, size_t n)
{
  if (w->err || w->n + n > w->cap) { w->err = 1; return; }
  memcpy(w->p + w->n, d, n);
  w->n += n;
}
void pth_w_u8(struct pth_w *w, unsigned v) { uint8_t b = (uint8_t)v; wput(w, &b, 1); }
void pth_w_u16(struct pth_w *w, unsigned v) { uint8_t b[2] = { (uint8_t)(v >> 8), (uint8_t)v }; wput(w, b, 2); }
void pth_w_u32(struct pth_w *w, uint32_t v) { uint8_t b[4]; put32(b, v); wput(w, b, 4); }
void pth_w_u64(struct pth_w *w, uint64_t v) { pth_w_u32(w, (uint32_t)(v >> 32)); pth_w_u32(w, (uint32_t)v); }
void pth_w_bytes(struct pth_w *w, const void *d, size_t n) { wput(w, d, n); }
void pth_w_str(struct pth_w *w, const char *s)
{
  size_t n = strlen(s);
  if (n > 255) n = 255;
  pth_w_u8(w, (unsigned)n);
  wput(w, s, n);
}

static const uint8_t *rget(struct pth_r *r, size_t n)
{
  if (r->err || r->i + n > r->n) { r->err = 1; return NULL; }
  const uint8_t *p = r->p + r->i;
  r->i += n;
  return p;
}
unsigned pth_r_u8(struct pth_r *r) { const uint8_t *p = rget(r, 1); return p ? p[0] : 0; }
unsigned pth_r_u16(struct pth_r *r) { const uint8_t *p = rget(r, 2); return p ? (unsigned)(p[0] << 8 | p[1]) : 0; }
uint32_t pth_r_u32(struct pth_r *r) { const uint8_t *p = rget(r, 4); return p ? get32(p) : 0; }
uint64_t pth_r_u64(struct pth_r *r) { uint64_t hi = pth_r_u32(r); return hi << 32 | pth_r_u32(r); }
const uint8_t *pth_r_bytes(struct pth_r *r, size_t n) { return rget(r, n); }
int pth_r_str(struct pth_r *r, char *out, size_t cap)
{
  unsigned n = pth_r_u8(r);
  const uint8_t *p = rget(r, n);
  if (!p || n + 1 > cap) { r->err = 1; if (cap) out[0] = 0; return -1; }
  /* Printable ASCII plus well-formed 2- and 3-byte UTF-8 (names like "Pokémon" or "Peña"). Refused: controls, DEL,
   * C1 controls, overlong forms, surrogates and 4-byte sequences, so every accepted string is also valid modified
   * UTF-8 for JNI NewStringUTF on the phone. */
  for (unsigned i = 0; i < n; ) {
    unsigned c = p[i], len, cp;
    if (c < 0x80) { if (c < 0x20 || c == 0x7F) goto bad; i++; continue; }
    if (c >= 0xC2 && c <= 0xDF) { len = 2; cp = c & 0x1F; }
    else if (c >= 0xE0 && c <= 0xEF) { len = 3; cp = c & 0x0F; }
    else goto bad;
    if (i + len > n) goto bad;
    for (unsigned k = 1; k < len; k++) {
      if ((p[i + k] & 0xC0) != 0x80) goto bad;
      cp = cp << 6 | (p[i + k] & 0x3F);
    }
    if (cp < 0xA0 || (len == 3 && cp < 0x800) || (cp >= 0xD800 && cp <= 0xDFFF)) goto bad;
    i += len;
  }
  memcpy(out, p, n);
  out[n] = 0;
  return 0;
bad:
  r->err = 1; out[0] = 0; return -1;
}

/* ---------------------------------------------------------------- PTU1 (UDP side channel) */
void pth_udp_key(const uint8_t conn_key[32], uint8_t ukey[32])
{
  static const uint8_t zero[32];                  /* RFC 5869 default salt: HashLen zero bytes */
  pth_hkdf_sha256(conn_key, 32, zero, sizeof(zero), (const uint8_t *)"PTU1 udp", 8, ukey, 32);
}

static void put64(uint8_t *p, uint64_t v) { for (int i = 0; i < 8; i++) p[i] = (uint8_t)(v >> (56 - 8 * i)); }
static uint64_t get64(const uint8_t *p) { uint64_t v = 0; for (int i = 0; i < 8; i++) v = v << 8 | p[i]; return v; }

size_t pth_udp_seal(const uint8_t ukey[32], char dir, uint64_t token, uint64_t seq, uint8_t type,
                    const void *body, size_t blen, uint8_t *out, size_t cap)
{
  if (blen + PTU_OVERHEAD > cap || blen + PTU_OVERHEAD > PTU_MAX) return 0;
  memcpy(out, "PTU1", 4);
  put64(out + 4, token);
  put64(out + 12, seq);
  out[20] = type;
  if (blen) memmove(out + 21, body, blen);
  uint8_t tag[32];
  pth_hmac_sha256_3(ukey, 32, &dir, 1, out, 21 + blen, NULL, 0, tag);
  memcpy(out + 21 + blen, tag, 16);
  return 21 + blen + 16;
}

uint64_t pth_udp_token(const uint8_t *buf, size_t n)
{
  if (n < PTU_OVERHEAD || n > PTU_MAX || memcmp(buf, "PTU1", 4)) return 0;
  return get64(buf + 4);
}

int pth_udp_open(const uint8_t ukey[32], char dir, const uint8_t *buf, size_t n, uint64_t *seq, uint8_t *type,
                 const uint8_t **body, size_t *blen)
{
  if (!pth_udp_token(buf, n)) return -1;
  uint8_t tag[32];
  pth_hmac_sha256_3(ukey, 32, &dir, 1, buf, n - 16, NULL, 0, tag);
  if (!pth_ct_equal(tag, buf + n - 16, 16)) return -1;
  *seq = get64(buf + 12);
  *type = buf[20];
  *body = buf + 21;
  *blen = n - PTU_OVERHEAD;
  return 0;
}

int pth_sys_max_players(const char *sys_id, const char **label)
{
  static const struct { const char *id, *label; int cap; } T[] = {
    { "gba",    "GBA",     4 },
    { "gb",     "GB",      2 },
    { "nes",    "NES",     2 },
    { "snes",   "SNES",    2 },
    { "neogeo", "Neo Geo", 2 },
    { "psx",    "PS1",     2 },
    { "n64",    "N64",     4 },
  };
  if (sys_id) {
    for (size_t i = 0; i < sizeof(T) / sizeof(T[0]); i++) {
      if (!strcmp(sys_id, T[i].id)) {
        if (label) *label = T[i].label;
        return T[i].cap;
      }
    }
  }
  if (label) *label = (sys_id && *sys_id) ? sys_id : "this system";
  return 2;
}
