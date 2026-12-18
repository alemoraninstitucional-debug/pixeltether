/* PTH1 video codec v1. Stream: a sequence of ops
 *   0x00 n        n lines (1..255) unchanged
 *   0x01 <line>   one line: c < 0x80 -> c+1 literal pixels (little endian) follow; c >= 0x80 -> the next pixel
 *                 repeated c-0x7E times (2..129). */
#include <stdlib.h>
#include <string.h>
#include "pth_codec.h"

int pth_enc_init(struct pth_enc *e, unsigned w, unsigned h)
{
  if (!w || !h || w > 1024 || h > 1024) return -1;
  e->w = w; e->h = h;
  e->prev = calloc((size_t)w * h, 2);
  return e->prev ? 0 : -1;
}

void pth_enc_free(struct pth_enc *e) { free(e->prev); e->prev = NULL; }

size_t pth_v1_max(unsigned w, unsigned h)
{
  return (size_t)h * (1 + 2 * w + (w + 127) / 128) + 2 * (h / 255 + 2);
}

static size_t enc_line(const uint16_t *p, unsigned w, uint8_t *o)
{
  size_t k = 0;
  unsigned x = 0;
  while (x < w) {
    unsigned r = 1;
    while (x + r < w && r < 129 && p[x + r] == p[x]) r++;
    if (r >= 2) {
      o[k++] = (uint8_t)(0x7E + r);
      o[k++] = (uint8_t)p[x]; o[k++] = (uint8_t)(p[x] >> 8);
      x += r;
      continue;
    }
    unsigned l = 0, s = x;
    while (x < w && l < 128 && !(x + 1 < w && p[x + 1] == p[x])) { x++; l++; }
    if (!l) { x++; l = 1; }
    o[k++] = (uint8_t)(l - 1);
    for (unsigned i = 0; i < l; i++) { o[k++] = (uint8_t)p[s + i]; o[k++] = (uint8_t)(p[s + i] >> 8); }
  }
  return k;
}

size_t pth_enc_v1(struct pth_enc *e, const uint16_t *fb, size_t pitch_px, int keyframe, uint8_t *out, size_t cap)
{
  if (cap < pth_v1_max(e->w, e->h)) return 0;
  size_t k = 0;
  unsigned skip = 0;
  for (unsigned y = 0; y < e->h; y++) {
    const uint16_t *l = fb + (size_t)y * pitch_px;
    uint16_t *pl = e->prev + (size_t)y * e->w;
    if (!keyframe && !memcmp(l, pl, e->w * 2)) {
      if (++skip == 255) { out[k++] = 0; out[k++] = 255; skip = 0; }
      continue;
    }
    if (skip) { out[k++] = 0; out[k++] = (uint8_t)skip; skip = 0; }
    out[k++] = 1;
    k += enc_line(l, e->w, out + k);
    memcpy(pl, l, e->w * 2);
  }
  if (skip) { out[k++] = 0; out[k++] = (uint8_t)skip; }
  if (!k) { out[k++] = 0; out[k++] = 0; }          /* never empty: "0 lines unchanged" */
  return k;
}

int pth_dec_init(struct pth_dec *d, unsigned w, unsigned h)
{
  if (!w || !h || w > 1024 || h > 1024) return -1;
  d->w = w; d->h = h;
  d->img = calloc((size_t)w * h, 2);
  return d->img ? 0 : -1;
}

void pth_dec_free(struct pth_dec *d) { free(d->img); d->img = NULL; }

int pth_dec_v1(struct pth_dec *d, const uint8_t *in, size_t n)
{
  size_t k = 0;
  unsigned y = 0;
  while (k < n) {
    uint8_t op = in[k++];
    if (op == 0) {
      if (k >= n) return -1;
      y += in[k++];
      if (y > d->h) return -1;
      continue;
    }
    if (op != 1 || y >= d->h) return -1;
    uint16_t *row = d->img + (size_t)y * d->w;
    unsigned x = 0;
    while (x < d->w) {
      if (k >= n) return -1;
      uint8_t c = in[k++];
      if (c < 0x80) {
        unsigned l = c + 1u;
        if (x + l > d->w || k + 2 * l > n) return -1;
        for (unsigned i = 0; i < l; i++, k += 2) row[x++] = (uint16_t)(in[k] | in[k + 1] << 8);
      } else {
        unsigned r = c - 0x7Eu;
        if (x + r > d->w || k + 2 > n) return -1;
        uint16_t v = (uint16_t)(in[k] | in[k + 1] << 8);
        k += 2;
        while (r--) row[x++] = v;
      }
    }
    y++;
  }
  return 0;
}
