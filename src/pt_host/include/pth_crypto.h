/* pt_host crypto helpers (portable C99). */
#ifndef PTH_CRYPTO_H
#define PTH_CRYPTO_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PTH_DH_LEN 256          /* ffdhe2048 public values, big endian */
#define PTH_BN_LIMBS 64

typedef struct { uint32_t l[PTH_BN_LIMBS]; } pth_bn;
typedef struct { uint64_t opaque[16]; } pth_sha256_ctx;   /* big enough for pt_sha256 */

void pth_sha256(const void *d, size_t n, uint8_t out[32]);
void pth_sha256_init(pth_sha256_ctx *c);
void pth_sha256_update(pth_sha256_ctx *c, const void *d, size_t n);
void pth_sha256_final(pth_sha256_ctx *c, uint8_t out[32]);
void pth_hmac_sha256(const uint8_t *key, size_t klen, const void *d, size_t n, uint8_t out[32]);
void pth_hmac_sha256_3(const uint8_t *key, size_t klen, const void *a, size_t an, const void *b, size_t bn,
                       const void *c, size_t cn, uint8_t out[32]);
void pth_hkdf_sha256(const uint8_t *ikm, size_t ikm_len, const uint8_t *salt, size_t salt_len,
                     const uint8_t *info, size_t info_len, uint8_t *out, size_t out_len);
int pth_random(void *buf, size_t n);
int pth_ct_equal(const void *a, const void *b, size_t n);
int pth_hex_decode(const char *hex, size_t hexlen, uint8_t *out, size_t outlen);
void pth_hex_encode(const uint8_t *d, size_t n, char *out);   /* out: 2n+1 */

void pth_bn_from_bytes(pth_bn *r, const uint8_t *be, size_t n);
void pth_bn_to_bytes(const pth_bn *a, uint8_t be[PTH_DH_LEN]);
int pth_dh_keypair(uint8_t priv[32], uint8_t pub[PTH_DH_LEN]);
int pth_dh_valid_public(const uint8_t pub[PTH_DH_LEN]);       /* 1 = in the prime-order subgroup */
int pth_dh_shared(const uint8_t priv[32], const uint8_t peer[PTH_DH_LEN], uint8_t shared[PTH_DH_LEN]);

#ifdef __cplusplus
}
#endif

#endif
