/* libgbm.so.1 for consoles without one (muOS). malisx2 calls it only to show pictures through DRM, which the cores never
 * ask of it: they read theirs back. Every call says "no". GPL-2.0-or-later. */
void *gbm_create_device(int fd) { (void)fd; return 0; }
void gbm_device_destroy(void *d) { (void)d; }
void *gbm_bo_create(void *d, unsigned w, unsigned h, unsigned f, unsigned u) { (void)d; (void)w; (void)h; (void)f; (void)u; return 0; }
void gbm_bo_destroy(void *b) { (void)b; }
unsigned gbm_bo_get_stride(void *b) { (void)b; return 0; }
int gbm_bo_get_fd(void *b) { (void)b; return -1; }
