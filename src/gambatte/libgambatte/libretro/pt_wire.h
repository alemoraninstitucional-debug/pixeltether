/* PixelTether v0.7 wire primitives for the Gambatte Direct Link (GPLv2).
 *
 * C-compatible header (also included by the C test harness).  Built on
 * pt_sha256.h (copied from gpSP's libretro/pt_sha256.h, not modified).
 *
 * Protocol "pt7" (contract section 4):
 *
 *   HELLO (28 bytes, each side sends one right after the TCP connect)
 *     'P' 'T' 0x07 role('H' host | 'G' guest) nonce[16] session_id[8]
 *   AUTH  (33 bytes, sent after the peer's HELLO was accepted)
 *     'A' tag[32],  tag = HMAC-SHA256(session_key,
 *                         "pt7-auth" | role | nonce_sender | nonce_receiver | session_id)
 *   Both tags must verify (mutual proof of the key; the role byte and the two
 *   nonces make a reflected or replayed AUTH useless).
 *
 *   FRAME (23 bytes, fixed size, every later byte on the TCP stream)
 *     session_id[8] seq[4, big endian] len[1] payload[2] tag[8]
 *     tag = first 8 bytes of HMAC-SHA256(session_key,
 *                         dir | session_id | seq | len | payload)
 *     dir = 'H' or 'G' (role of the SENDER, implicit, not on the wire).
 *   len must be 2 (stock Gambatte serial frame: data, fast-CGB flag).
 *   seq counts frames per direction from 0; a frame with a wrong session id,
 *   length, tag or sequence is dropped and counted, never parsed.
 */
#ifndef PT_WIRE_H
#define PT_WIRE_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "pt_sha256.h"

#define PT_PROTO_VERSION 7
#define PT_HELLO_LEN 28
#define PT_AUTH_LEN 33
#define PT_FRAME_PAYLOAD 2
#define PT_FRAME_LEN 23
#define PT_NONCE_LEN 16

enum {
	PT_FRAME_OK = 0,
	PT_FRAME_BAD_SID = 1,
	PT_FRAME_BAD_LEN = 2,
	PT_FRAME_BAD_TAG = 3,
	PT_FRAME_BAD_SEQ = 4
};

static void pt_hmac_sha256(const uint8_t *key, size_t klen, const uint8_t *msg, size_t mlen, uint8_t out[32])
{
	uint8_t k[64], pad[64], inner[32];
	pt_sha256 s;
	size_t i;
	memset(k, 0, sizeof(k));
	if (klen > 64) {
		pt_sha256_init(&s); pt_sha256_update(&s, key, klen); pt_sha256_final(&s, k);
	} else {
		memcpy(k, key, klen);
	}
	for (i = 0; i < 64; i++) pad[i] = k[i] ^ 0x36;
	pt_sha256_init(&s); pt_sha256_update(&s, pad, 64); pt_sha256_update(&s, msg, mlen); pt_sha256_final(&s, inner);
	for (i = 0; i < 64; i++) pad[i] = k[i] ^ 0x5c;
	pt_sha256_init(&s); pt_sha256_update(&s, pad, 64); pt_sha256_update(&s, inner, 32); pt_sha256_final(&s, out);
}

/* constant-time equality; 1 if equal */
static int pt_ct_eq(const uint8_t *a, const uint8_t *b, size_t n)
{
	uint8_t d = 0;
	size_t i;
	for (i = 0; i < n; i++) d |= (uint8_t)(a[i] ^ b[i]);
	return d == 0;
}

/* lowercase hex only; exactly 2*n chars (s need not be terminated). 1 on success. */
static int pt_hex_decode(const char *s, size_t nchars, uint8_t *out)
{
	size_t i;
	if (nchars & 1) return 0;
	for (i = 0; i < nchars; i++) {
		char c = s[i];
		int v;
		if (c >= '0' && c <= '9') v = c - '0';
		else if (c >= 'a' && c <= 'f') v = c - 'a' + 10;
		else return 0;
		if (i & 1) out[i >> 1] |= (uint8_t)v; else out[i >> 1] = (uint8_t)(v << 4);
	}
	return 1;
}

static void pt_auth_tag(const uint8_t key[32], uint8_t role, const uint8_t *nonce_sender,
                        const uint8_t *nonce_receiver, const uint8_t sid[8], uint8_t out[32])
{
	uint8_t m[8 + 1 + PT_NONCE_LEN + PT_NONCE_LEN + 8];
	memcpy(m, "pt7-auth", 8);
	m[8] = role;
	memcpy(m + 9, nonce_sender, PT_NONCE_LEN);
	memcpy(m + 9 + PT_NONCE_LEN, nonce_receiver, PT_NONCE_LEN);
	memcpy(m + 9 + 2 * PT_NONCE_LEN, sid, 8);
	pt_hmac_sha256(key, 32, m, sizeof(m), out);
}

static void pt_frame_tag(const uint8_t key[32], uint8_t dir, const uint8_t sid[8], uint32_t seq,
                         uint8_t len, const uint8_t *payload, uint8_t tag[8])
{
	uint8_t m[1 + 8 + 4 + 1 + PT_FRAME_PAYLOAD], h[32];
	m[0] = dir;
	memcpy(m + 1, sid, 8);
	m[9] = (uint8_t)(seq >> 24); m[10] = (uint8_t)(seq >> 16); m[11] = (uint8_t)(seq >> 8); m[12] = (uint8_t)seq;
	m[13] = len;
	m[14] = payload[0]; m[15] = payload[1];
	pt_hmac_sha256(key, 32, m, sizeof(m), h);
	memcpy(tag, h, 8);
}

static void pt_frame_encode(const uint8_t key[32], uint8_t dir, const uint8_t sid[8], uint32_t seq,
                            const uint8_t payload[2], uint8_t out[PT_FRAME_LEN])
{
	memcpy(out, sid, 8);
	out[8] = (uint8_t)(seq >> 24); out[9] = (uint8_t)(seq >> 16); out[10] = (uint8_t)(seq >> 8); out[11] = (uint8_t)seq;
	out[12] = PT_FRAME_PAYLOAD;
	out[13] = payload[0]; out[14] = payload[1];
	pt_frame_tag(key, dir, sid, seq, PT_FRAME_PAYLOAD, payload, out + 15);
}

/* Check a received frame; payload is copied out only when PT_FRAME_OK.
 * dir = role of the peer (the sender). */
static int pt_frame_check(const uint8_t key[32], uint8_t dir, const uint8_t sid[8], uint32_t expect_seq,
                          const uint8_t in[PT_FRAME_LEN], uint8_t payload[2])
{
	uint8_t tag[8];
	uint32_t seq;
	if (!pt_ct_eq(in, sid, 8)) return PT_FRAME_BAD_SID;
	if (in[12] != PT_FRAME_PAYLOAD) return PT_FRAME_BAD_LEN;
	seq = (uint32_t)in[8] << 24 | (uint32_t)in[9] << 16 | (uint32_t)in[10] << 8 | in[11];
	pt_frame_tag(key, dir, sid, seq, in[12], in + 13, tag);
	if (!pt_ct_eq(tag, in + 15, 8)) return PT_FRAME_BAD_TAG;
	if (seq != expect_seq) return PT_FRAME_BAD_SEQ;
	payload[0] = in[13]; payload[1] = in[14];
	return PT_FRAME_OK;
}

#endif
