/* pt_host crypto: SHA-256 (pt_sha256.h), HMAC, HKDF, 2048-bit modular exponentiation (Montgomery, 32-bit
 * limbs) for the RFC 7919 ffdhe2048 group, OS randomness. Portable C99, no external libraries. */
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>
#if defined(__linux__)
#include <sys/syscall.h>
#endif
#include "pth_crypto.h"
#include "pt_sha256.h"

void pth_sha256(const void *d, size_t n, uint8_t out[32])
{
  pt_sha256 s;
  pt_sha256_init(&s);
  pt_sha256_update(&s, d, n);
  pt_sha256_final(&s, out);
}

void pth_sha256_init(pth_sha256_ctx *c) { pt_sha256_init((pt_sha256 *)c->opaque); }
void pth_sha256_update(pth_sha256_ctx *c, const void *d, size_t n) { pt_sha256_update((pt_sha256 *)c->opaque, d, n); }
void pth_sha256_final(pth_sha256_ctx *c, uint8_t out[32]) { pt_sha256_final((pt_sha256 *)c->opaque, out); }

void pth_hmac_sha256_3(const uint8_t *key, size_t klen, const void *a, size_t an, const void *b, size_t bn,
                       const void *c, size_t cn, uint8_t out[32])
{
  uint8_t k[64], ipad[64], opad[64], inner[32];
  memset(k, 0, sizeof(k));
  if (klen > 64) pth_sha256(key, klen, k);
  else memcpy(k, key, klen);
  for (int i = 0; i < 64; i++) { ipad[i] = k[i] ^ 0x36; opad[i] = k[i] ^ 0x5c; }
  pt_sha256 s;
  pt_sha256_init(&s);
  pt_sha256_update(&s, ipad, 64);
  if (an) pt_sha256_update(&s, a, an);
  if (bn) pt_sha256_update(&s, b, bn);
  if (cn) pt_sha256_update(&s, c, cn);
  pt_sha256_final(&s, inner);
  pt_sha256_init(&s);
  pt_sha256_update(&s, opad, 64);
  pt_sha256_update(&s, inner, 32);
  pt_sha256_final(&s, out);
}

void pth_hmac_sha256(const uint8_t *key, size_t klen, const void *d, size_t n, uint8_t out[32])
{
  pth_hmac_sha256_3(key, klen, d, n, NULL, 0, NULL, 0, out);
}

void pth_hkdf_sha256(const uint8_t *ikm, size_t ikm_len, const uint8_t *salt, size_t salt_len,
                     const uint8_t *info, size_t info_len, uint8_t *out, size_t out_len)
{
  uint8_t prk[32], t[32];
  size_t tl = 0, done = 0;
  pth_hmac_sha256(salt, salt_len, ikm, ikm_len, prk);
  for (uint8_t i = 1; done < out_len; i++) {
    pth_hmac_sha256_3(prk, 32, t, tl, info, info_len, &i, 1, t);
    tl = 32;
    size_t n = out_len - done < 32 ? out_len - done : 32;
    memcpy(out + done, t, n);
    done += n;
  }
}

int pth_random(void *buf, size_t n)
{
  uint8_t *p = buf;
#if defined(__linux__) && defined(SYS_getrandom)
  while (n) {
    long r = syscall(SYS_getrandom, p, n, 0);
    if (r < 0) { if (errno == EINTR) continue; break; }
    p += r; n -= (size_t)r;
  }
  if (!n) return 0;
#endif
  int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
  if (fd < 0) return -1;
  while (n) {
    ssize_t r = read(fd, p, n);
    if (r <= 0) { if (r < 0 && errno == EINTR) continue; close(fd); return -1; }
    p += r; n -= (size_t)r;
  }
  close(fd);
  return 0;
}

int pth_ct_equal(const void *a, const void *b, size_t n)
{
  const uint8_t *x = a, *y = b;
  uint8_t d = 0;
  for (size_t i = 0; i < n; i++) d |= x[i] ^ y[i];
  return d == 0;
}

/* ---------------------------------------------------------------- 2048-bit arithmetic */
#define NL PTH_BN_LIMBS
typedef uint32_t limb;

static const char FFDHE2048_HEX[] =
  "FFFFFFFFFFFFFFFFADF85458A2BB4A9AAFDC5620273D3CF1D8B9C583CE2D3695A9E13641146433FB"
  "CC939DCE249B3EF97D2FE363630C75D8F681B202AEC4617AD3DF1ED5D5FD65612433F51F5F066ED0"
  "856365553DED1AF3B557135E7F57C935984F0C70E0E68B77E2A689DAF3EFE8721DF158A136ADE735"
  "30ACCA4F483A797ABC0AB182B324FB61D108A94BB2C8E3FBB96ADAB760D7F4681D4F42A3DE394DF4"
  "AE56EDE76372BB190B07A7C8EE0A6D709E02FCE1CDF7E2ECC03404CD28342F619172FE9CE98583FF"
  "8E4F1232EEF28183C3FE3B1B4C6FAD733BB5FCBC2EC22005C58EF1837D1683B2C6F34A26C1B2EFFA"
  "886B423861285C97FFFFFFFFFFFFFFFF";

static int hexval(int c)
{
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

int pth_hex_decode(const char *hex, size_t hexlen, uint8_t *out, size_t outlen)
{
  if (hexlen != outlen * 2) return -1;
  for (size_t i = 0; i < outlen; i++) {
    int a = hexval(hex[2 * i]), b = hexval(hex[2 * i + 1]);
    if (a < 0 || b < 0) return -1;
    out[i] = (uint8_t)(a << 4 | b);
  }
  return 0;
}

void pth_hex_encode(const uint8_t *d, size_t n, char *out)
{
  static const char h[] = "0123456789abcdef";
  for (size_t i = 0; i < n; i++) { out[2 * i] = h[d[i] >> 4]; out[2 * i + 1] = h[d[i] & 15]; }
  out[2 * n] = 0;
}

void pth_bn_from_bytes(pth_bn *r, const uint8_t *be, size_t n)
{
  memset(r, 0, sizeof(*r));
  for (size_t i = 0; i < n && i < NL * 4; i++) {
    size_t bit = i;                                   /* byte index from the least significant end */
    r->l[bit / 4] |= (limb)be[n - 1 - i] << (8 * (bit % 4));
  }
}

void pth_bn_to_bytes(const pth_bn *a, uint8_t be[PTH_DH_LEN])
{
  for (size_t i = 0; i < PTH_DH_LEN; i++) be[PTH_DH_LEN - 1 - i] = (uint8_t)(a->l[i / 4] >> (8 * (i % 4)));
}

static int bn_cmp(const limb *a, const limb *b)
{
  for (int i = NL - 1; i >= 0; i--)
    if (a[i] != b[i]) return a[i] < b[i] ? -1 : 1;
  return 0;
}

static limb bn_sub(limb *r, const limb *a, const limb *b)
{
  uint64_t borrow = 0;
  for (int i = 0; i < NL; i++) {
    uint64_t d = (uint64_t)a[i] - b[i] - borrow;
    r[i] = (limb)d;
    borrow = (d >> 63) & 1;
  }
  return (limb)borrow;
}

static struct { int ready; limb p[NL], q[NL], r2[NL], one_m[NL]; limb n0inv; } G;

/* t = a * b * R^-1 mod p (CIOS) */
static void mont_mul(limb *out, const limb *a, const limb *b)
{
  limb t[NL + 2];
  memset(t, 0, sizeof(t));
  for (int i = 0; i < NL; i++) {
    uint64_t c = 0;
    for (int j = 0; j < NL; j++) {
      uint64_t s = (uint64_t)t[j] + (uint64_t)a[j] * b[i] + c;
      t[j] = (limb)s; c = s >> 32;
    }
    uint64_t s = (uint64_t)t[NL] + c;
    t[NL] = (limb)s; t[NL + 1] = (limb)(s >> 32);
    limb m = t[0] * G.n0inv;
    s = (uint64_t)t[0] + (uint64_t)m * G.p[0];
    c = s >> 32;
    for (int j = 1; j < NL; j++) {
      s = (uint64_t)t[j] + (uint64_t)m * G.p[j] + c;
      t[j - 1] = (limb)s; c = s >> 32;
    }
    s = (uint64_t)t[NL] + c;
    t[NL - 1] = (limb)s;
    t[NL] = t[NL + 1] + (limb)(s >> 32);
  }
  if (t[NL] || bn_cmp(t, G.p) >= 0) bn_sub(t, t, G.p);
  memcpy(out, t, NL * sizeof(limb));
}

static void group_init(void)
{
  if (G.ready) return;
  uint8_t pb[PTH_DH_LEN];
  pth_hex_decode(FFDHE2048_HEX, sizeof(FFDHE2048_HEX) - 1, pb, PTH_DH_LEN);
  pth_bn tmp;
  pth_bn_from_bytes(&tmp, pb, PTH_DH_LEN);
  memcpy(G.p, tmp.l, sizeof(G.p));
  /* q = (p - 1) / 2 */
  for (int i = 0; i < NL; i++) G.q[i] = (G.p[i] >> 1) | (i + 1 < NL ? G.p[i + 1] << 31 : 0);
  limb x = 1;
  for (int i = 0; i < 5; i++) x *= 2 - G.p[0] * x;
  G.n0inv = (limb)(0u - x);
  /* R mod p, then R^2 mod p by doubling */
  limb r[NL];
  memset(r, 0, sizeof(r));
  r[0] = 1;
  for (int i = 0; i < 2 * 32 * NL; i++) {
    limb carry = r[NL - 1] >> 31;
    for (int j = NL - 1; j > 0; j--) r[j] = r[j] << 1 | r[j - 1] >> 31;
    r[0] <<= 1;
    if (carry || bn_cmp(r, G.p) >= 0) bn_sub(r, r, G.p);
    if (i == 32 * NL - 1) memcpy(G.one_m, r, sizeof(r));       /* R mod p = 1 in Montgomery form */
  }
  memcpy(G.r2, r, sizeof(r));
  G.ready = 1;
}

/* r = base^exp mod p; exp given as limbs (little endian), nbits significant bits */
static void modexp(limb *r, const limb *base, const limb *exp, int nbits)
{
  limb bm[NL], acc[NL];
  mont_mul(bm, base, G.r2);
  memcpy(acc, G.one_m, sizeof(acc));
  for (int i = nbits - 1; i >= 0; i--) {
    mont_mul(acc, acc, acc);
    if ((exp[i / 32] >> (i % 32)) & 1) mont_mul(acc, acc, bm);
  }
  limb one[NL];
  memset(one, 0, sizeof(one));
  one[0] = 1;
  mont_mul(r, acc, one);
}

int pth_dh_keypair(uint8_t priv[32], uint8_t pub[PTH_DH_LEN])
{
  group_init();
  if (pth_random(priv, 32)) return -1;
  priv[0] |= 0x80;                                   /* 256-bit exponent, like net_pair.py */
  pth_bn e, g, r;
  pth_bn_from_bytes(&e, priv, 32);
  memset(&g, 0, sizeof(g));
  g.l[0] = 2;
  modexp(r.l, g.l, e.l, 256);
  pth_bn_to_bytes(&r, pub);
  return 0;
}

int pth_dh_valid_public(const uint8_t pub[PTH_DH_LEN])
{
  group_init();
  pth_bn y, r, two, pm2;
  pth_bn_from_bytes(&y, pub, PTH_DH_LEN);
  memset(&two, 0, sizeof(two));
  two.l[0] = 2;
  memcpy(pm2.l, G.p, sizeof(G.p));
  pm2.l[0] -= 2;                                     /* p - 2 (p is odd, low limb 0xFFFFFFFF) */
  if (bn_cmp(y.l, two.l) < 0 || bn_cmp(y.l, pm2.l) > 0) return 0;
  modexp(r.l, y.l, G.q, 2047);
  limb one[NL];
  memset(one, 0, sizeof(one));
  one[0] = 1;
  return bn_cmp(r.l, one) == 0;
}

int pth_dh_shared(const uint8_t priv[32], const uint8_t peer[PTH_DH_LEN], uint8_t shared[PTH_DH_LEN])
{
  group_init();
  pth_bn e, y, r;
  pth_bn_from_bytes(&e, priv, 32);
  pth_bn_from_bytes(&y, peer, PTH_DH_LEN);
  modexp(r.l, y.l, e.l, 256);
  pth_bn_to_bytes(&r, shared);
  return 0;
}
