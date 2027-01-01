/* GLideN64's copies between the N64's memory and a picture: NEON (n_) against the plain code (c_). tools/t_rdram_copy.sh */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
typedef uint32_t u32; typedef uint8_t u8;
extern u8 *RDRAM; extern u32 RDRAMSize;
u8 *RDRAM; u32 RDRAMSize;
int c_gli_r2c_copy_image(u32, u32, u32 *, u32, u32, int), n_gli_r2c_copy_image(u32, u32, u32 *, u32, u32, int);
int c_gli_fb_rdram_copy_valid(u32, const u8 *, u32), n_gli_fb_rdram_copy_valid(u32, const u8 *, u32);
static u32 seed = 1;
static u32 rnd(u32 n) { seed = seed * 1664525u + 1013904223u; return (u32)(((uint64_t)seed * n) >> 32); }
enum { MEM = 1 << 20, OUT = 700 * 500 };
int main(void)
{
	static u32 a[OUT + 16], b[OUT + 16];
	u32 k, i, bad = 0, drew = 0, valid = 0, calls = 20000;
	RDRAM = aligned_alloc(4096, MEM); RDRAMSize = MEM / 2 - 1;
	for (i = 0; i < MEM / 4; i++) ((u32 *)RDRAM)[i] = rnd(~0u) ^ rnd(~0u) << 7;
	for (i = 0; i < 65536; i++) ((uint16_t *)RDRAM)[i ^ 1] = (uint16_t)i;	/* every colour */
	memset(RDRAM + 200000, 0, 60000);
	for (k = 0; k < calls; k++) {
		u32 size = 2 + rnd(2), w = 1 + rnd(k % 50 ? 90 : 640), h = 1 + rnd(k % 50 ? 40 : 480), at = rnd(4) ? rnd(MEM / 2) : MEM / 2 - 1 - rnd(3000), n = w * h;
		int full = (int)rnd(2), x, y;
		if (k == 0) size = 2, w = 320, h = 204, at = 0, full = 0, n = w * h;
		memset(a, 0x5a, (n + 16) * 4); memset(b, 0x5a, (n + 16) * 4);
		x = c_gli_r2c_copy_image(at, size, a, w, h, full); y = n_gli_r2c_copy_image(at, size, b, w, h, full);
		drew += x != 0;
		if (x != y || memcmp(a, b, (n + 16) * 4)) { if (!bad++) printf("picture: address %u size %u %ux%u full %d: %d %d\n", at, size, w, h, full, x, y); }
	}
	for (k = 0; k < calls; k++) {
		static u8 copy[MEM / 2];
		u32 at = rnd(MEM / 8) & ~3u, n = k % 50 ? rnd(6000) : rnd(150000), wrong = rnd(n / 200 + 3), x, y;
		memcpy(copy, RDRAM + at, n);
		for (i = 0; i < wrong && n > 4; i++) copy[rnd(n)] ^= 1u << rnd(8);
		x = c_gli_fb_rdram_copy_valid(at, copy, n); y = n_gli_fb_rdram_copy_valid(at, copy, n);
		valid += x != 0;
		if (x != y) { if (!bad++) printf("copy: address %u size %u wrong %u: %u %u\n", at, n, wrong, x, y); }
	}
	printf("%u pictures (%u not empty), %u copies (%u valid), different: %u\n", calls, drew, calls, valid, bad);
	return bad != 0 || drew < calls / 2 || valid < calls / 10 || valid > calls * 9 / 10;
}
