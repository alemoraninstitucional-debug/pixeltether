/* glibc namespace reuse check: dlmopen(LM_ID_NEWLM) + dlclose of the core N times.
 * Mirrors what the visible core does for its hidden GBA on every Cable Link session. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv)
{
  int n = argc > 2 ? atoi(argv[2]) : 20;
  for (int i = 0; i < n; i++) {
    void *h = dlmopen(LM_ID_NEWLM, argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!h) { printf("iter %d: dlmopen failed: %s\n", i, dlerror()); return 1; }
    Lmid_t id = -1;
    dlinfo(h, RTLD_DI_LMID, &id);
    int rc = dlclose(h);
    printf("iter %d: ok lmid=%ld dlclose=%d\n", i, (long)id, rc);
  }
  return 0;
}
