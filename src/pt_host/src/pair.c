/* PTC7 pairing (wire-compatible with src/app/pixeltether/backend/net_pair.py, protocol "pt7"):
 * ffdhe2048 Diffie-Hellman, session id and key, HMAC confirm / reject. Pure state machine: no sockets. */
#include <stdio.h>
#include <string.h>
#include "pth_crypto.h"
#include "pth_pair.h"

#define MAGIC "PTC7"
static const char INFO[] = "pixeltether v0.7";

/* Value of a string field in a flat JSON object without escapes. 0 = found. */
int pth_json_str(const char *js, size_t n, const char *key, char *out, size_t outlen)
{
  char pat[32];
  int pl = snprintf(pat, sizeof(pat), "\"%s\"", key);
  if (pl <= 0 || (size_t)pl >= sizeof(pat)) return -1;
  for (size_t i = 0; i + (size_t)pl <= n; i++) {
    if (memcmp(js + i, pat, (size_t)pl)) continue;
    size_t j = i + (size_t)pl;
    while (j < n && (js[j] == ' ' || js[j] == '\t')) j++;
    if (j >= n || js[j] != ':') continue;
    j++;
    while (j < n && (js[j] == ' ' || js[j] == '\t')) j++;
    if (j >= n || js[j] != '"') return -1;
    j++;
    size_t k = 0;
    while (j < n && js[j] != '"') {
      if (js[j] == '\\' || (unsigned char)js[j] < 0x20 || k + 1 >= outlen) return -1;
      out[k++] = js[j++];
    }
    if (j >= n) return -1;
    out[k] = 0;
    return 0;
  }
  return -1;
}

static int valid_name(const char *s)
{
  size_t n = strlen(s);
  if (n < 1 || n > 24) return 0;
  for (size_t i = 0; i < n; i++) {
    char c = s[i];
    int alnum = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
    if (!alnum && (i == 0 || !(c == ' ' || c == '_' || c == '.' || c == '-'))) return 0;
  }
  return 1;
}

int pth_pair_init(struct pth_pair *p, const char *name, int auto_confirm)
{
  memset(p, 0, sizeof(*p));
  p->auto_confirm = auto_confirm;
  if (name && valid_name(name)) snprintf(p->name, sizeof(p->name), "%s", name);
  uint8_t nb[8];
  if (pth_random(nb, sizeof(nb)) || pth_dh_keypair(p->x, p->pub)) return -1;
  pth_hex_encode(nb, 8, p->nonce);
  p->state = PTH_PAIR_WAITING;
  return 0;
}

void pth_pair_set_kind(struct pth_pair *p, const char *kind)
{
  if (!p) return;
  if (kind && !strcmp(kind, "console")) snprintf(p->local_kind, sizeof(p->local_kind), "%s", kind);
  else p->local_kind[0] = 0;
}

static size_t frame_hello(const struct pth_pair *p, uint8_t *out, size_t len)
{
  char k[PTH_DH_LEN * 2 + 1];
  pth_hex_encode(p->pub, PTH_DH_LEN, k);
  int n = snprintf((char *)out, len, MAGIC "{\"t\":\"h\",\"p\":\"pt7\",\"n\":\"%s\",\"k\":\"%s\"", p->nonce, k);
  if (n <= 0 || (size_t)n >= len) return 0;
  if (p->name[0]) n += snprintf((char *)out + n, len - (size_t)n, ",\"nm\":\"%s\"", p->name);
  if (n <= 0 || (size_t)n >= len) return 0;
  if (p->local_kind[0]) n += snprintf((char *)out + n, len - (size_t)n, ",\"pk\":\"%s\"", p->local_kind);
  if (n <= 0 || (size_t)n + 2 > len) return 0;
  out[n++] = '}';
  out[n] = 0;
  return (size_t)n;
}

static void mac_hex(const struct pth_pair *p, const char *label, char out[33])
{
  uint8_t m[32];
  pth_hmac_sha256_3(p->key, 32, label, strlen(label), p->sid, strlen(p->sid), NULL, 0, m);
  pth_hex_encode(m, 16, out);
}

static size_t frame_mac(const struct pth_pair *p, const char *t, const char *label, uint8_t *out, size_t len)
{
  char m[33];
  mac_hex(p, label, m);
  int n = snprintf((char *)out, len, MAGIC "{\"t\":\"%s\",\"m\":\"%s\"}", t, m);
  return n > 0 && (size_t)n < len ? (size_t)n : 0;
}

size_t pth_pair_tick(struct pth_pair *p, uint8_t out[2][PTH_PAIR_DGRAM])
{
  if (p->state == PTH_PAIR_REJECTED || p->state == PTH_PAIR_FAILED) return 0;
  size_t k = 0;
  p->lens[0] = 0;
  if ((p->lens[k] = frame_hello(p, out[k], PTH_PAIR_DGRAM))) k++;
  if (p->have_key && p->local_ok && (p->lens[k] = frame_mac(p, "c", "confirm", out[k], PTH_PAIR_DGRAM)))
    k++;
  return k;
}

static void advance(struct pth_pair *p)
{
  if (p->local_ok && p->peer_ok && p->state == PTH_PAIR_PENDING) p->state = PTH_PAIR_CONFIRMED;
}

int pth_pair_confirm(struct pth_pair *p)
{
  if (p->state != PTH_PAIR_PENDING && p->state != PTH_PAIR_CONFIRMED) return -1;
  p->local_ok = 1;
  advance(p);
  return 0;
}

size_t pth_pair_reject(struct pth_pair *p, uint8_t out[PTH_PAIR_DGRAM])
{
  p->state = PTH_PAIR_REJECTED;
  return p->have_key ? frame_mac(p, "r", "reject", out, PTH_PAIR_DGRAM) : 0;
}

size_t pth_pair_on_message(struct pth_pair *p, const uint8_t *d, size_t n, uint8_t out[PTH_PAIR_DGRAM])
{
  if (n < 4 || n > PTH_PAIR_DGRAM || memcmp(d, MAGIC, 4)) return 0;
  if (p->state == PTH_PAIR_REJECTED || p->state == PTH_PAIR_FAILED) return 0;
  const char *js = (const char *)d + 4;
  size_t jn = n - 4;
  char t[4], buf[PTH_DH_LEN * 2 + 2];
  if (pth_json_str(js, jn, "t", t, sizeof(t))) return 0;
  if (!strcmp(t, "h")) {
    char proto[16], nonce[20], name[32] = "";
    if (pth_json_str(js, jn, "p", proto, sizeof(proto)) || strcmp(proto, "pt7")) return 0;
    if (pth_json_str(js, jn, "n", nonce, sizeof(nonce)) || strlen(nonce) != 16) return 0;
    if (pth_json_str(js, jn, "k", buf, sizeof(buf)) || strlen(buf) != PTH_DH_LEN * 2) return 0;
    if (!strcmp(nonce, p->nonce)) return 0;                       /* our own hello reflected */
    uint8_t nb[8], y[PTH_DH_LEN];
    if (pth_hex_decode(nonce, 16, nb, 8) || pth_hex_decode(buf, PTH_DH_LEN * 2, y, PTH_DH_LEN)) return 0;
    if (p->have_key) {
      if (!memcmp(p->peer_pub, y, PTH_DH_LEN) && !strcmp(p->peer_nonce, nonce))
        return p->local_ok ? frame_mac(p, "c", "confirm", out, PTH_PAIR_DGRAM) : 0;
      return 0;                                                   /* peer key/nonce frozen once bound */
    }
    if (p->local_ok || p->state == PTH_PAIR_CONFIRMED) return 0;
    if (!pth_dh_valid_public(y)) return 0;
    memcpy(p->peer_pub, y, PTH_DH_LEN);
    snprintf(p->peer_nonce, sizeof(p->peer_nonce), "%s", nonce);
    p->peer_name[0] = 0;
    if (!pth_json_str(js, jn, "nm", name, sizeof(name)) && valid_name(name))
      snprintf(p->peer_name, sizeof(p->peer_name), "%s", name);
    {
      char pk[16] = "";
      p->peer_kind[0] = 0;
      if (!pth_json_str(js, jn, "pk", pk, sizeof(pk)) && !strcmp(pk, "console"))
        snprintf(p->peer_kind, sizeof(p->peer_kind), "%s", pk);
    }
    /* session id = sha256("pt7 sid" + lo + hi)[:8] (hex strings, lexicographic) */
    const char *lo = strcmp(p->nonce, nonce) <= 0 ? p->nonce : nonce;
    const char *hi = lo == p->nonce ? nonce : p->nonce;
    uint8_t h[32], sidb[8], shared[PTH_DH_LEN];
    pth_sha256_ctx c;
    pth_sha256_init(&c);
    pth_sha256_update(&c, "pt7 sid", 7);
    pth_sha256_update(&c, lo, 16);
    pth_sha256_update(&c, hi, 16);
    pth_sha256_final(&c, h);
    memcpy(sidb, h, 8);
    pth_hex_encode(sidb, 8, p->sid);
    pth_dh_shared(p->x, y, shared);
    pth_hkdf_sha256(shared, PTH_DH_LEN, sidb, 8, (const uint8_t *)INFO, sizeof(INFO) - 1, p->key, 32);
    uint8_t pc[32];
    pth_hmac_sha256(p->key, 32, "pair", 4, pc);
    snprintf(p->code, sizeof(p->code), "%04u", (unsigned)(((pc[0] << 8) | pc[1]) % 10000));
    p->have_key = 1;
    p->state = PTH_PAIR_PENDING;
    p->peer_ok = 0;
    if (p->auto_confirm) pth_pair_confirm(p);
    return frame_hello(p, out, PTH_PAIR_DGRAM);
  }
  if ((!strcmp(t, "c") || !strcmp(t, "r")) && p->have_key) {
    char m[40], want[33];
    if (pth_json_str(js, jn, "m", m, sizeof(m))) return 0;
    mac_hex(p, t[0] == 'c' ? "confirm" : "reject", want);
    if (strlen(m) != 32 || !pth_ct_equal(m, want, 32)) return 0;
    if (p->state == PTH_PAIR_CONFIRMED)
      return t[0] == 'c' && p->local_ok ? frame_mac(p, "c", "confirm", out, PTH_PAIR_DGRAM) : 0;
    if (t[0] == 'r') {
      p->state = PTH_PAIR_REJECTED; p->error = PTH_ERR_REJECTED;
      return 0;
    }
    p->peer_ok = 1;
    advance(p);
    return p->local_ok ? frame_mac(p, "c", "confirm", out, PTH_PAIR_DGRAM) : 0;
  }
  return 0;
}
