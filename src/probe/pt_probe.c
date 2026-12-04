/* pt_probe: load-probe for libretro cores (PixelTether v0.7).
 *
 * Usage: pt_probe <core.so>
 * dlopen()s the core, requires retro_api_version() == 1 and a working
 * retro_get_system_info(), prints one JSON object on stdout.
 * Exit code 0 = ok, 1 = failed (JSON has "ok":false and "error"), 2 = usage.
 * No libretro.h needed: the struct layout is declared locally.
 *
 * Build notes (done by the coordinator, in the glibc 2.28 chroot, per arch):
 *   gcc -O2 -Wall -o bin/<arch>/pt_probe src/probe/pt_probe.c -ldl
 *   (aarch64: aarch64-linux-gnu-gcc, armhf: arm-linux-gnueabihf-gcc, same flags)
 * The result must be placed in the package as bin/<arch>/pt_probe (mode 0755).
 */
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

struct pt_system_info {
    const char *library_name;
    const char *library_version;
    const char *valid_extensions;
    unsigned char need_fullpath;
    unsigned char block_extract;
};

static void jstr(const char *k, const char *v, int comma)
{
    const unsigned char *p = (const unsigned char *)(v ? v : "");
    printf("%s\"%s\":\"", comma ? "," : "", k);
    for (; *p; p++) {
        if (*p == '"' || *p == '\\') printf("\\%c", *p);
        else if (*p < 0x20 || *p >= 0x7f) printf("\\u%04x", *p);
        else putchar(*p);
    }
    putchar('"');
}

static int fail(const char *path, const char *why)
{
    printf("{");
    printf("\"ok\":false");
    jstr("path", path, 1);
    jstr("error", why, 1);
    printf("}\n");
    return 1;
}

int main(int argc, char **argv)
{
    void *h;
    unsigned (*api)(void);
    void (*gsi)(struct pt_system_info *);
    struct pt_system_info si;
    unsigned v;

    if (argc != 2) {
        fprintf(stderr, "usage: pt_probe <core.so>\n");
        return 2;
    }
    h = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!h) {
        const char *e = dlerror();
        return fail(argv[1], e ? e : "dlopen failed");
    }
    api = (unsigned (*)(void))dlsym(h, "retro_api_version");
    gsi = (void (*)(struct pt_system_info *))dlsym(h, "retro_get_system_info");
    if (!api) return fail(argv[1], "retro_api_version missing");
    if (!gsi) return fail(argv[1], "retro_get_system_info missing");
    v = api();
    if (v != 1) return fail(argv[1], "retro_api_version != 1");
    memset(&si, 0, sizeof si);
    gsi(&si);
    if (!si.library_name || !si.library_name[0])
        return fail(argv[1], "retro_get_system_info returned no library_name");
    printf("{\"ok\":true,\"api_version\":%u", v);
    jstr("path", argv[1], 1);
    jstr("library_name", si.library_name, 1);
    jstr("library_version", si.library_version, 1);
    jstr("valid_extensions", si.valid_extensions, 1);
    printf(",\"need_fullpath\":%s,\"block_extract\":%s}\n",
           si.need_fullpath ? "true" : "false", si.block_extract ? "true" : "false");
    return 0;
}
