/* Native code trust for phone rooms (docs/ARCHITECTURE.md "Core trust").
 * The server loads a core library ONLY when its sha256 (and size, ABI, build id) is in the trusted list the
 * app gives it: the list bundled in the APK plus entries from official core release manifests fetched over
 * verified TLS. A library a console uploads is hashed on arrival and refused unless it is listed. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pt_host.h"
#include "pth_crypto.h"

int pth_gba_header_ok(const uint8_t *rom, size_t size)
{
  if (!rom || size < 0xC0 || size > PTH_MAX_ROM) return -1;
  if (rom[0xB2] != 0x96) return -1;
  uint8_t c = 0;
  for (unsigned i = 0xA0; i <= 0xBC; i++) c = (uint8_t)(c - rom[i]);
  c = (uint8_t)(c - 0x19);
  return rom[0xBD] == c ? 0 : -1;
}

static int hexval(int c)
{
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

/* line: <sha256 hex, lowercase> <size> <link_abi> <abi> <build id ...> */
unsigned pth_trust_parse(const char *text, struct pth_trusted_core *out, unsigned max)
{
  unsigned n = 0;
  const char *p = text;
  while (p && *p && n < max) {
    const char *e = strchr(p, '\n');
    size_t len = e ? (size_t)(e - p) : strlen(p);
    char line[256];
    if (len < sizeof(line) && len && p[0] != '#') {
      memcpy(line, p, len);
      line[len] = 0;
      char hex[80], abi[32];
      unsigned long size, link;
      int used = 0;
      if (sscanf(line, "%79s %lu %lu %31s %n", hex, &size, &link, abi, &used) == 4 && used > 0 &&
          strlen(hex) == 64 && size > 0 && size <= PTH_MAX_CORE) {
        struct pth_trusted_core *t = &out[n];
        memset(t, 0, sizeof(*t));
        int ok = 1;
        for (int i = 0; i < 32 && ok; i++) {
          int a = hexval(hex[2 * i]), b = hexval(hex[2 * i + 1]);
          if (a < 0 || b < 0) ok = 0;
          else t->sha256[i] = (uint8_t)(a << 4 | b);
        }
        const char *bid = line + used;
        size_t bl = strlen(bid);
        while (bl && (bid[bl - 1] == '\r' || bid[bl - 1] == ' ')) bl--;
        if (ok && bl && bl < sizeof(t->build_id)) {
          memcpy(t->build_id, bid, bl);
          snprintf(t->abi, sizeof(t->abi), "%s", abi);
          t->size = (uint32_t)size;
          t->link_abi = (uint32_t)link;
          n++;
        }
      }
    }
    p = e ? e + 1 : NULL;
  }
  return n;
}

int pth_file_sha256(const char *path, uint8_t out[32], uint64_t *size)
{
  FILE *f = fopen(path, "rb");
  if (!f) return -1;
  pth_sha256_ctx c;
  pth_sha256_init(&c);
  uint8_t buf[65536];
  size_t k;
  uint64_t total = 0;
  while ((k = fread(buf, 1, sizeof(buf), f)) > 0) {
    pth_sha256_update(&c, buf, k);
    total += k;
  }
  int bad = ferror(f);
  fclose(f);
  if (bad) return -1;
  pth_sha256_final(&c, out);
  if (size) *size = total;
  return 0;
}

const struct pth_trusted_core *pth_trust_find(const struct pth_trusted_core *list, unsigned n, const uint8_t sha[32],
                                              const char *abi, const char *build_id)
{
  for (unsigned i = 0; i < n; i++)
    if (!memcmp(list[i].sha256, sha, 32) && (!abi || !strcmp(list[i].abi, abi)) &&
        (!build_id || !strcmp(list[i].build_id, build_id)))
      return &list[i];
  return NULL;
}

int pth_core_trusted(const struct pth_trusted_core *list, unsigned n, const char *path, const char *abi,
                     const char *build_id, const struct pth_trusted_core **entry)
{
  uint8_t sha[32];
  uint64_t size = 0;
  if (pth_file_sha256(path, sha, &size)) return -1;
  const struct pth_trusted_core *t = pth_trust_find(list, n, sha, abi, build_id);
  if (!t || t->size != size) return -1;
  if (entry) *entry = t;
  return 0;
}
