/* Video codecs of PTH1. Negotiated per console in WELCOME:
 *   PTH_CODEC_V1   lossless: lines unchanged since the previous SENT frame are skipped, the others are coded
 *                  as 16-bit run length. Cheap (about 0.05 ms per 240x160 frame on a desktop core), good for 2D.
 *   PTH_CODEC_H264 reserved (Android MediaCodec low-latency encoder, software decode on the consoles). Not
 *                  implemented in 0.1.0.
 * Pixels: RGB565, any size up to 1024x1024. The stream is ordered (TCP), so a delta always refers to the
 * previous frame the same receiver got; frames the sender drops are simply never encoded. */
#ifndef PTH_CODEC_H
#define PTH_CODEC_H
#include <stddef.h>
#include <stdint.h>

enum { PTH_CODEC_V1 = 1, PTH_CODEC_H264 = 2 };
enum { PTH_PIX_RGB565 = 1 };

struct pth_enc { unsigned w, h; uint16_t *prev; };
struct pth_dec { unsigned w, h; uint16_t *img; };

int pth_enc_init(struct pth_enc *e, unsigned w, unsigned h);
void pth_enc_free(struct pth_enc *e);
size_t pth_v1_max(unsigned w, unsigned h);                    /* worst-case output size */
/* keyframe: code every line. Returns the bytes written (0 only on error). */
size_t pth_enc_v1(struct pth_enc *e, const uint16_t *fb, size_t pitch_px, int keyframe, uint8_t *out, size_t cap);

int pth_dec_init(struct pth_dec *d, unsigned w, unsigned h);
void pth_dec_free(struct pth_dec *d);
int pth_dec_v1(struct pth_dec *d, const uint8_t *in, size_t n);   /* 0 = ok, -1 = malformed */

#endif
