/* The NEON mixers of rsp-hle's alist.c and audio.c against their C, on the same noise: every buffer, RDRAM and state after each call. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <boolean.h>
#include "alist.h"
#include "audio.h"
#include "hle_internal.h"
#define F(ret, name, args) ret c_##name args; ret n_##name args;
F(void, alist_envmix_audio1, (struct hle_t*, bool, bool, uint16_t, uint16_t, uint16_t, uint16_t, uint16_t, uint16_t, int16_t, int16_t, const int16_t*, const int16_t*, const int32_t*, uint32_t))
F(void, alist_envmix_lin, (struct hle_t*, bool, uint16_t, uint16_t, uint16_t, uint16_t, uint16_t, uint16_t, int16_t, int16_t, const int16_t*, const int16_t*, const int32_t*, uint32_t, enum alist_envmix_input))
F(void, alist_envmix_nead, (struct hle_t*, bool, uint16_t, uint16_t, uint16_t, uint16_t, uint16_t, unsigned, uint16_t*, uint16_t*, const int16_t*, unsigned, bool))
F(void, alist_mix, (struct hle_t*, uint16_t, uint16_t, uint16_t, int16_t))
F(void, alist_mix_audio, (struct hle_t*, uint16_t, uint16_t, uint16_t, int16_t))
F(void, alist_mix_audio_bc, (struct hle_t*, uint16_t, uint16_t, uint16_t, int16_t))
F(void, alist_mix_nead, (struct hle_t*, uint16_t, uint16_t, uint16_t, int16_t))
F(void, alist_resample, (struct hle_t*, bool, bool, uint16_t, uint16_t, uint16_t, uint32_t, uint32_t))
F(void, alist_resample_audio, (struct hle_t*, uint16_t, bool, bool, uint16_t, uint16_t, uint16_t, uint32_t, uint32_t))
F(void, alist_resample_nead, (struct hle_t*, uint16_t, unsigned, uint16_t, uint16_t, uint16_t, uint32_t, uint32_t))
F(void, alist_resample_naudio, (struct hle_t*, bool, uint16_t, uint16_t, uint16_t, uint32_t, uint32_t))
F(void, adpcm_compute_residuals, (int16_t*, const int16_t*, const int16_t*, const int16_t*, size_t))
static uint64_t s = 88172645463325252ull;
static uint32_t R(void) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return (uint32_t)(s >> 16); }
static int16_t V(void) { static const int16_t e[] = { 0, 1, -1, 32767, -32768, 0x4000, -0x4000, 32766 }; return R() % 5 ? (int16_t)(R() >> (R() % 3)) : e[R() % 8]; }
static struct hle_t *a, *b;
static uint8_t *ra, *rb;
enum { RAM = 1 << 16 };
static uint16_t at(int fine) { uint16_t x = R() % 0xc00; return fine ? x & ~(R() % 4 ? 15 : R() % 2 ? 7 : 1) : x & ~15; }
void c_HleWarnMessage(void *u, const char *m, ...) { (void)u; (void)m; }
void n_HleWarnMessage(void *u, const char *m, ...) { (void)u; (void)m; }
int main(void)
{
    static const char *name[] = { "envmix_audio1", "envmix_lin", "envmix_nead", "mix", "mix_audio", "mix_audio_bc", "mix_nead", "resample", "resample_audio", "resample_nead", "resample_naudio", "adpcm" };
    unsigned bad[12] = { 0 }, t, i, n = 240000;
    a = calloc(1, sizeof *a); b = calloc(1, sizeof *b); ra = malloc(RAM + 64); rb = malloc(RAM + 64);
    for (t = 0; t < n; t++) {
        unsigned k = t % 12;
        uint16_t p[5], c = (R() % 24 + 1) * 16; int16_t dry = V(), wet = V(), vol[2] = { V(), V() }, tg[2] = { V(), V() }; int32_t rt[2] = { (int32_t)R() >> (R() % 20), (int32_t)R() >> (R() % 20) };
        uint32_t ad = (R() % (RAM - 256)) & ~7u, pitch = R() % 0x20000;
        if (t % 240 < 12) {
            for (i = 0; i < sizeof a->alist_buffer / 2; i++) ((int16_t *)a->alist_buffer)[i] = V();
            for (i = 0; i < RAM / 2; i++) ((int16_t *)ra)[i] = V();
            memcpy(b->alist_buffer, a->alist_buffer, sizeof a->alist_buffer); memcpy(rb, ra, RAM);
            a->dram = ra; b->dram = rb;
        }
        for (i = 0; i < 5; i++) p[i] = at(R() % 2);
        if (R() % 4 == 0) p[R() % 5] = p[R() % 5];
#define B(f, ...) c_##f(a, __VA_ARGS__); n_##f(b, __VA_ARGS__)
        switch (k) {
        case 0: { bool in = R() % 3 == 0, aux = R() & 1; for (i = 0; i < 5; i++) p[i] &= ~1; B(alist_envmix_audio1, in, aux, p[0], p[1], p[2], p[3], p[4], c, dry, wet, vol, tg, rt, ad); break; }
        case 1: { bool in = R() % 3 == 0; int mode = R() % 3; for (i = 0; i < 5; i++) p[i] &= ~3; B(alist_envmix_lin, in, p[0], p[1], p[2], p[3], p[4], c, dry, wet, vol, tg, rt, ad, (enum alist_envmix_input)mode); break; }
        case 2: { uint16_t ev[3] = { R(), R(), R() }, st[3] = { R(), R(), R() }, e2[3], s2[3]; int16_t x[4]; unsigned g = R() & 1 ? 8 : 16; bool sw = R() & 1, by = R() & 1;
            for (i = 0; i < 4; i++) x[i] = R() & 1 ? -1 : 0; if (R() % 4 == 0) ev[2] = -st[2]; for (i = 0; i < 5; i++) p[i] &= ~3; memcpy(e2, ev, 6); memcpy(s2, st, 6);
            c_alist_envmix_nead(a, sw, p[0], p[1], p[2], p[3], p[4], c / 2, ev, st, x, g, by); n_alist_envmix_nead(b, sw, p[0], p[1], p[2], p[3], p[4], c / 2, e2, s2, x, g, by); if (memcmp(ev, e2, 6)) bad[k]++; break; }
        case 3: { uint16_t q = c + R() % 16; p[0] += R() % 0x500; B(alist_mix, p[0], p[1], q, dry); break; }
        case 4: B(alist_mix_audio, p[0], p[1], c, dry); break;
        case 5: B(alist_mix_audio_bc, p[0], p[1], c, dry); break;
        case 6: B(alist_mix_nead, p[0], p[1], c, dry); break;
        case 7: { bool in = R() & 1; B(alist_resample, in, 0, p[0] & ~1, (p[1] & ~1) + 16, c, pitch, ad); break; }
        case 8: { bool in = R() & 1, f2 = R() & 1; B(alist_resample_audio, 0xf90, in, f2, p[0] & ~1, (p[1] & ~1) + 32, c, pitch, ad); break; }
        case 9: { unsigned fl = R() % 3 ? R() & 1 : R() % 6; B(alist_resample_nead, 0xfb0, fl, p[0] & ~1, (p[1] & ~1) + 32, c, pitch, ad); break; }
        case 10: { bool in = R() & 1; B(alist_resample_naudio, in, p[0] & ~1, (p[1] & ~1) + 16, c, pitch, ad); break; }
        case 11: { int16_t cb[16], src[8], d[16], d2[16]; unsigned w = 6 + 2 * (R() % 2); for (i = 0; i < 16; i++) cb[i] = V(), d[i] = d2[i] = V(); for (i = 0; i < 8; i++) src[i] = V();
            c_adpcm_compute_residuals(d, src, cb, d + 14, w); n_adpcm_compute_residuals(d2, src, cb, d2 + 14, w); c_adpcm_compute_residuals(d + 8, src, cb, d + 6, 8); n_adpcm_compute_residuals(d2 + 8, src, cb, d2 + 6, 8); if (memcmp(d, d2, 32)) bad[k]++; break; }
        }
        if (memcmp(a->alist_buffer, b->alist_buffer, sizeof a->alist_buffer) || memcmp(&a->alist_naudio, &b->alist_naudio, sizeof a->alist_naudio) || ((t % 240 > 227 || bad[k]) && memcmp(ra, rb, RAM))) {
            bad[k]++; memcpy(b->alist_buffer, a->alist_buffer, sizeof a->alist_buffer); b->alist_naudio = a->alist_naudio; memcpy(rb, ra, RAM);
        }
    }
    for (i = t = 0; i < 12; i++) { printf("%-16s %u calls, %u differ\n", name[i], n / 12, bad[i]); t += bad[i]; }
    return t != 0;
}
