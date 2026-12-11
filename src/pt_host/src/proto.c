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
